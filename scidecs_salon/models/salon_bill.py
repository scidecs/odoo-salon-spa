# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_round

from . import compat
from .account import NOT_PAID

KINDS = [("service", "Service"), ("product", "Product"), ("package", "Package"), ("membership", "Membership"), ("fee", "Fee"), ("tip", "Tip")]
MANAGER = "scidecs_salon.group_salon_manager"


class SalonBill(models.Model):
    """What a client pays. It becomes one Odoo invoice with exactly the same total."""
    _name = "salon.bill"
    _description = "Bill"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "visit_at desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Bill No.", required=True, readonly=True, copy=False, default="New", index=True)
    client_id = fields.Many2one("salon.client", required=True, check_company=True, tracking=True, index=True, ondelete="restrict")
    partner_id = fields.Many2one("res.partner", string="Bill To", compute="_compute_partner_id", store=True, readonly=False,
                                 required=True, precompute=True, ondelete="restrict")
    branch_id = fields.Many2one("salon.branch", required=True, check_company=True, index=True,
                                default=lambda self: self.env["salon.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True, precompute=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    booking_id = fields.Many2one("salon.booking", string="Booking", check_company=True, readonly=True, index=True, ondelete="restrict")
    visit_at = fields.Datetime(string="Date", required=True, default=lambda self: fields.Datetime.now())
    state = fields.Selection([("draft", "Open"), ("done", "Finished"), ("cancelled", "Cancelled")], string="Status", default="draft",
                             required=True, readonly=True, copy=False, tracking=True, index=True)
    tax_mode = fields.Char(readonly=True, copy=False)
    line_ids = fields.One2many("salon.bill.line", "bill_id", string="Lines", copy=True)

    # Offers and credit
    code_offer_id = fields.Many2one("salon.offer", string="Offer From Code", readonly=True, copy=False, check_company=True)
    no_offer = fields.Boolean(string="No Automatic Offer", copy=False)
    offer_id = fields.Many2one("salon.offer", string="Offer", compute="_compute_offer_id", store=True, copy=False)
    discount_note = fields.Char(string="Discount Used", compute="_compute_offer_id", store=True)
    bonus_use = fields.Monetary(string="Use Bonus Credit", copy=False)
    paid_use = fields.Monetary(string="Use Paid Credit", copy=False)
    credit_paid = fields.Monetary(related="client_id.credit_paid", string="Paid Credit Left")
    credit_bonus = fields.Monetary(related="client_id.credit_bonus", string="Bonus Credit Left")
    credit_use_ids = fields.One2many("salon.credit.use", "bill_id", readonly=True)

    # Amounts
    amount_before = fields.Monetary(string="Before Discounts", compute="_compute_amounts", store=True)
    amount_off = fields.Monetary(string="Discounts", compute="_compute_amounts", store=True)
    bonus_applied = fields.Monetary(string="Bonus Credit Used", compute="_compute_amounts", store=True)
    amount_untaxed = fields.Monetary(string="Before Tax", compute="_compute_amounts", store=True)
    amount_tax = fields.Monetary(string="Tax", compute="_compute_amounts", store=True)
    amount_total = fields.Monetary(string="Total", compute="_compute_amounts", store=True, tracking=True)
    payment_ids = fields.One2many("account.payment", "salon_bill_id", string="Payments", readonly=True)
    amount_paid = fields.Monetary(string="Paid", compute="_compute_balance", store=True)
    balance = fields.Monetary(string="To Pay", compute="_compute_balance", store=True)
    invoice_id = fields.Many2one("account.move", string="Invoice", readonly=True, copy=False, index=True)
    package_ids = fields.One2many("salon.client.package", "bill_id", string="Packages Sold")
    commission_ids = fields.One2many("salon.commission", "bill_id", groups=MANAGER)

    @api.depends("client_id")
    def _compute_partner_id(self):
        for bill in self:
            client = bill.client_id.sudo()
            company_pays = client.family_id.active and client.family_id.kind == "corporate"
            bill.partner_id = (client.family_id.payer_id if company_pays else client).partner_id

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            branch = self.env["salon.branch"].browse(vals.get("branch_id")) or self.env["salon.branch"]._get()
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].with_company(branch.company_id).next_by_code("salon.bill") or "New"
            if not self.env.su:
                for key in ("state", "invoice_id", "code_offer_id"):
                    vals.pop(key, None)
            vals["tax_mode"] = compat.document_tax_mode(branch.company_id.sudo())
        return super().create(vals_list)

    # Set by the app only; everything else is fixed once a bill is finished.
    OWN = {"state", "invoice_id", "tax_mode", "name", "code_offer_id", "offer_id", "discount_note", "amount_total", "amount_untaxed",
           "amount_tax", "amount_before", "amount_off", "bonus_applied", "amount_paid", "balance", "company_id"}
    FIXED = {"client_id", "partner_id", "branch_id", "booking_id", "visit_at", "line_ids", "no_offer", "bonus_use", "paid_use"}

    def write(self, vals):
        if not self.env.su:
            if self.OWN & set(vals):
                raise AccessError(self.env._("Use the buttons on the bill."))
            if self.FIXED & set(vals):
                self._check_open()
            if {"client_id", "partner_id"} & set(vals) and any(b._live_payments() for b in self):
                raise UserError(self.env._("A payment is already recorded on this bill, so the client can't change."))
        return super().write(vals)

    @api.constrains("bonus_use", "paid_use")
    def _check_credit(self):
        if any(b.bonus_use < 0 or b.paid_use < 0 for b in self):
            raise ValidationError(self.env._("Credit used can't be negative."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_empty(self):
        for bill in self:
            if bill.state == "done" or bill.sudo().payment_ids or bill.invoice_id:
                raise UserError(self.env._("%s is finished or has payments and can't be deleted.", bill.name))

    def _check_open(self):
        for bill in self:
            if bill.state != "draft":
                raise UserError(self.env._("%s is no longer open.", bill.name))

    @api.model
    def _from_booking(self, booking):
        """Open the bill of a visit, with package sessions already set where the client has them."""
        bill = self.create({"client_id": booking.client_id.id, "branch_id": booking.branch_id.id, "booking_id": booking.id,
                            "visit_at": booking.start or fields.Datetime.now()})
        for line in booking.line_ids:
            package = line.package_line_id if line.package_line_id.left > 0 else line.client_id._package_lines(line.service_id)[:1] \
                if not line.guest else line.package_line_id.browse()
            # The price agreed when booking counts, so the line is written with the app's own rights.
            self.env["salon.bill.line"].sudo().create({
                "bill_id": bill.id, "kind": "service", "service_id": line.service_id.id, "quantity": 1, "price_unit": line.price,
                "staff_id": line.staff_id.id, "staff2_id": line.staff2_id.id, "booking_line_id": line.id, "upsell": line.upsell,
                "sold_by_id": line.sold_by_id.id, "package_line_id": package.id,
                "name": "%s (%s)" % (line.service_id.name, line.guest or line.client_id.name)
                if line.guest or line.client_id != booking.client_id else line.service_id.name})
        return bill

    # ------------------------------------------------------------------ price: offer, member discount, manual discount, bonus credit
    def _priced_lines(self):
        """Lines that offers, member discounts and bonus credit can lower."""
        return self.line_ids.filtered(lambda l: l.kind in ("service", "product") and not l.package_line_id and l.quantity > 0)

    def _member_off(self, rest):
        client = self.client_id.sudo()._origin
        if not client:
            return {}, ""
        plan = client._membership(self.branch_id._local(self.visit_at or fields.Datetime.now()).date()).sudo().plan_id
        family = client.family_id if client.family_id.active else client.family_id.browse()
        off = {}
        for line in rest:
            percent = max(plan.service_discount if line.kind == "service" else plan.product_discount, family.discount)
            if percent:
                off[line] = rest[line] * percent / 100.0
        return off, plan.name or family.name or ""

    def _offer_off(self, offer, rest, member):
        """(amount off per line, note) for an offer together with, or instead of, the member discount."""
        alone = offer._amounts(list(rest), rest)
        if not offer.with_member:
            return alone
        left = {line: rest[line] - member.get(line, 0.0) for line in rest}
        extra = offer._amounts(list(rest), left)
        return {line: member.get(line, 0.0) + extra.get(line, 0.0) for line in rest} if extra else {}

    @api.depends("client_id", "branch_id", "visit_at", "booking_id.people", "no_offer", "code_offer_id", "line_ids.kind", "line_ids.service_id",
                 "line_ids.product_id", "line_ids.quantity", "line_ids.price_unit", "line_ids.package_line_id")
    def _compute_offer_id(self):
        for bill in self:
            rest = {line: line.quantity * line.price_unit for line in bill._priced_lines()}
            member, note = bill._member_off(rest)
            best, best_off, best_note = self.env["salon.offer"], sum(member.values()), note if member else ""
            offers = bill.code_offer_id
            if not offers and not bill.no_offer and rest and bill.company_id:
                offers = self.env["salon.offer"].search([("company_id", "=", bill.company_id.id), ("code", "in", (False, ""))])
            for offer in offers:
                if not rest or offer._why_not(bill):
                    continue
                off = sum(bill._offer_off(offer, rest, member).values())
                if off > best_off + 0.0001:
                    best, best_off = offer, off
                    best_note = "%s + %s" % (note, offer.name) if offer.with_member and member else offer.name
            bill.offer_id, bill.discount_note = best, best_note

    def _units(self):
        """Per line: (unit price after discounts, unit price after bonus credit too).

        Unit prices are rounded to the price precision, so the invoice line needs no discount and comes out the same.
        """
        self.ensure_one()
        digits = self.env["decimal.precision"].precision_get("Product Price")
        rest = {line: line.quantity * line.price_unit for line in self._priced_lines()}
        member, _note = self._member_off(rest)
        off = self._offer_off(self.offer_id, rest, member) if self.offer_id else member
        before = {}
        for line in self.line_ids:
            if line.package_line_id:
                before[line] = 0.0
            elif line in rest:
                unit = max(rest[line] - off.get(line, 0.0), 0.0) / line.quantity * (1 - line.discount / 100.0)
                before[line] = float_round(unit, precision_digits=digits)
            else:
                before[line] = float_round(line.price_unit * (1 - line.discount / 100.0), precision_digits=digits)
        after = dict(before)
        if self.bonus_use > 0 and rest:
            lines = self.line_ids.filtered(lambda l: l in rest)
            total = self._totals(lines, before)[2]
            if total > 0:
                keep = max(total - self.bonus_use, 0.0) / total
                for line in lines:
                    # Rounded up: the bill never drops by more than the bonus credit given.
                    after[line] = min(float_round(before[line] * keep, precision_digits=digits, rounding_method="UP"), before[line])
        return before, after

    def _totals(self, lines, units):
        """Odoo's own invoice tax engine, so the invoice gives the same figures."""
        lines = lines.sorted(lambda l: (l.sequence, l.id or l._origin.id or 0))
        if not lines:
            return 0.0, 0.0, 0.0
        return compat.tax_totals([(l, l._bill_product(), l.tax_ids, units[l], l.quantity) for l in lines],
                                 self.partner_id, self.currency_id, self.company_id, self.tax_mode)

    @api.depends("line_ids.net_unit", "line_ids.before_unit", "line_ids.quantity", "line_ids.price_unit", "line_ids.tax_ids", "line_ids.sequence")
    def _compute_amounts(self):
        for bill in self:
            lines = bill.line_ids
            bill.amount_untaxed, bill.amount_tax, bill.amount_total = bill._totals(lines, {l: l.net_unit for l in lines})
            middle = bill._totals(lines, {l: l.before_unit for l in lines})[2]
            bill.bonus_applied = max(middle - bill.amount_total, 0.0)
            bill.amount_before = bill._totals(lines, {l: 0.0 if l.package_line_id else l.price_unit for l in lines})[2]
            bill.amount_off = bill.amount_before - middle

    def _money_lines(self):
        """Receivable lines of the payments, and of the entries that moved a payment to the person billed."""
        moved = self.env["account.move.line"].sudo().search([
            ("move_id.salon_bill_id", "in", self.ids), ("move_id.move_type", "=", "entry"), ("parent_state", "=", "posted"),
            ("account_id.account_type", "=", "asset_receivable")]) if self.ids else self.env["account.move.line"].sudo()
        return self._live_payments()._salon_party_line() | moved

    def _live_payments(self):
        return self.sudo().payment_ids.filtered(lambda p: p.state not in NOT_PAID)

    @api.depends("amount_total", "paid_use", "state", "payment_ids.state", "payment_ids.amount", "payment_ids.move_id.line_ids.amount_residual",
                 "invoice_id.amount_residual", "invoice_id.state")
    def _compute_balance(self):
        for bill in self:
            payments = bill._live_payments()
            bill.amount_paid = sum(p.amount if p.payment_type == "inbound" else -p.amount for p in payments)
            invoice = bill.sudo().invoice_id
            if bill.state == "cancelled":
                bill.balance = -bill.amount_paid
            elif invoice.state == "posted":
                # Also sees what an accountant registers on the invoice itself.
                bill.balance = invoice.amount_residual + sum(bill._money_lines().mapped("amount_residual"))
            else:
                bill.balance = bill.amount_total - bill.paid_use - bill.amount_paid

    # ------------------------------------------------------------------ buttons
    def _open_form(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "salon.bill", "view_mode": "form", "res_id": self.id}

    def action_use_credit(self):
        """Bonus credit first, because it can expire, then paid credit."""
        for bill in self:
            bill._check_open()
            bill.write({"bonus_use": 0, "paid_use": 0})
            priced = bill._priced_lines()
            room = bill._totals(priced, {l: l.before_unit for l in priced})[2]
            bill.bonus_use = min(bill.credit_bonus, room)
            bill.paid_use = min(bill.credit_paid, max(bill.amount_total - bill.amount_paid, 0))

    def action_no_credit(self):
        self.write({"bonus_use": 0, "paid_use": 0})

    def action_enter_code(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Offer Code"), "res_model": "salon.code", "view_mode": "form",
                "target": "new", "context": {"default_bill_id": self.id}}

    def _use_code(self, code):
        self._check_open()
        offer = self.env["salon.offer"]._find_code(code, self.company_id)
        why = offer._why_not(self)
        if why:
            raise UserError(self.env._("%(offer)s can't be used here: %(why)s.", offer=offer.name, why=why))
        self.sudo().code_offer_id = offer
        if self.offer_id != offer:
            self.sudo().code_offer_id = False
            raise UserError(self.env._("%s takes nothing off this bill, or the client already has a better discount.", offer.name))

    def action_remove_code(self):
        self._check_open()
        self.sudo().code_offer_id = False

    def action_pay(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Payment"), "res_model": "salon.payment", "view_mode": "form",
                "target": "new", "context": {"default_bill_id": self.id}}

    def action_view_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Invoice"), "res_model": "account.move", "view_mode": "form",
                "res_id": self.invoice_id.id}

    def action_print(self):
        self.ensure_one()
        return self.env.ref("scidecs_salon.report_bill").report_action(self)

    def action_cancel(self):
        for bill in self:
            bill._check_open()
            if not bill.currency_id.is_zero(bill.amount_paid):
                raise UserError(self.env._("Give the payment back before cancelling %s.", bill.name))
            bill.sudo().write({"state": "cancelled", "bonus_use": 0, "paid_use": 0})

    # ------------------------------------------------------------------ payments and invoice
    def _register_payment(self, amount, journal, inbound=True, reference=""):
        self.ensure_one()
        compat.check_access(self, "write")
        limit = self.balance if inbound else -self.balance
        if self.currency_id.compare_amounts(amount, limit) > 0:
            raise UserError(self.env._("Only %(amount)s is open on %(bill)s. Use Add Credit to take more.", amount=self.branch_id._money(max(limit, 0)), bill=self.name)
                            if inbound else self.env._("Only %s can be given back.", self.branch_id._money(max(limit, 0))))
        payment = self.branch_id._pay(self.partner_id, amount, journal, " ".join(filter(None, [self.name, reference])), inbound=inbound,
                                      salon_bill_id=self.id)
        self.message_post(body=(self.env._("Payment of %(amount)s recorded (%(journal)s).", amount=self.branch_id._money(amount), journal=journal.sudo().name)
                                if inbound else self.env._("%s given back.", self.branch_id._money(amount))))
        self._reconcile()
        return payment

    def _reconcile(self):
        for bill in self.sudo():
            lines = bill._money_lines().filtered(lambda l: l.partner_id == bill.partner_id)
            if bill.invoice_id.state == "posted":
                lines |= bill.invoice_id.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
            lines = lines.filtered(lambda l: not l.reconciled and l.parent_state == "posted")
            for account in lines.account_id:
                todo = lines.filtered(lambda l: l.account_id == account)
                if any(l.balance > 0 for l in todo) and any(l.balance < 0 for l in todo):
                    todo.reconcile()

    def _invoice_vals(self):
        self.ensure_one()
        vals = {
            "move_type": "out_invoice", "partner_id": self.partner_id.id, "company_id": self.company_id.id, "currency_id": self.currency_id.id,
            "invoice_origin": self.name, "salon_bill_id": self.id, "invoice_date": self.branch_id._today(),
            # The taxes on the bill are the ones on the invoice, and one amount is due today.
            "fiscal_position_id": False, "invoice_payment_term_id": False,
            "invoice_line_ids": [(0, 0, {
                "sequence": i, "product_id": line._bill_product().id, "name": line._invoice_text(), "quantity": line.quantity,
                "price_unit": line.net_unit, "discount": 0.0, "tax_ids": [(6, 0, line.tax_ids.ids)]})
                for i, line in enumerate(self.line_ids.sorted(lambda l: (l.sequence, l.id)), 1)]}
        Move = self.env["account.move"]
        if "invoice_cash_rounding_id" in Move._fields:
            vals["invoice_cash_rounding_id"] = False
        if self.tax_mode:
            vals["document_tax_mode"] = self.tax_mode
        if "l10n_in_state_id" in Move._fields and self.company_id.country_id.code == "IN" and self.company_id.state_id:
            vals["l10n_in_state_id"] = self.company_id.state_id.id  # the service is given at the branch
        return vals

    def action_finish(self):
        """Invoice the bill, use the credit, take products from stock, open packages and note the commission."""
        compat.check_access(self, "write")
        for bill in self:
            bill._check_open()
            self.env.cr.execute("UPDATE salon_bill SET write_date = write_date WHERE id = %s", [bill.id])
            bill._check_ready()
            bill.sudo()._finish()
        return True

    def _check_ready(self):
        self.ensure_one()
        money = self.branch_id._money
        # Read again after the lock: another bill may just have used the credit.
        (self.client_id | self.client_id._credit_owner()).invalidate_recordset(["credit_paid", "credit_bonus", "credit_total", "owes", "spent"])
        self.invalidate_recordset(["credit_paid", "credit_bonus"])
        if not self.line_ids:
            raise UserError(self.env._("%s has no lines.", self.name))
        if self.currency_id.compare_amounts(self.amount_total, 0) < 0:
            raise UserError(self.env._("The total of %s is negative.", self.name))
        if self.currency_id.compare_amounts(self.bonus_applied, self.credit_bonus) > 0:
            raise UserError(self.env._("%(client)s has only %(amount)s of bonus credit.", client=self.client_id.name, amount=money(self.credit_bonus)))
        if self.currency_id.compare_amounts(self.paid_use, self.credit_paid) > 0:
            raise UserError(self.env._("%(client)s has only %(amount)s of paid credit.", client=self.client_id.name, amount=money(self.credit_paid)))
        if self.currency_id.compare_amounts(self.balance, 0) < 0:
            raise UserError(self.env._("More was paid than the bill comes to. Lower the credit used or give money back."))
        if self.currency_id.compare_amounts(self.balance, 0) > 0 and not self.env.su and not self.env.user.has_group(MANAGER):
            limit = self.client_id.pay_later_limit
            if self.currency_id.compare_amounts(self.client_id.owes + self.balance, limit) > 0:
                raise UserError(self.env._("%(amount)s is still to pay. %(client)s may owe up to %(limit)s.", amount=money(self.balance),
                                           client=self.client_id.name, limit=money(limit)))
        offer = self.offer_id
        if offer.limit_total:
            # Hold the offer while its uses are counted, so the last one is not given twice.
            self.env.cr.execute("UPDATE salon_offer SET write_date = write_date WHERE id = %s", [offer.id])
        why = offer._why_not(self) if offer else False
        if why:
            raise UserError(self.env._("%(offer)s no longer fits this bill: %(why)s.", offer=offer.name, why=why))
        for line in self.line_ids:
            if line.kind == "service" and not line.staff_id:
                raise UserError(self.env._("Choose who did %s.", line.name))

    def _finish(self):
        self.ensure_one()
        owner, Commission = self.client_id._credit_owner(), self.env["salon.commission"]
        if self.paid_use > 0 and self.partner_id != owner.partner_id:
            # The credit belongs to the family's payer, so the bill is made out to them. What was paid already moves along.
            self.partner_id = owner.partner_id
            for line in self._money_lines().filtered(lambda l: l.partner_id != self.partner_id and l.amount_residual < 0):
                self.branch_id._move_advance(line, self.partner_id, -line.amount_residual, self.name).move_id.salon_bill_id = self
        if any(line.net_unit for line in self.line_ids):
            move = self.env["account.move"].with_company(self.company_id).create(self._invoice_vals())
            for ours, theirs in ((self.amount_untaxed, move.amount_untaxed), (self.amount_total, move.amount_total)):
                if self.currency_id.compare_amounts(ours, theirs):
                    raise UserError(self.env._("The invoice comes to %(invoice)s but the bill to %(bill)s, so nothing was saved. Check the taxes.",
                                               invoice=self.branch_id._money(theirs), bill=self.branch_id._money(ours)))
            move.action_post()
            self.invoice_id = move
        self.state = "done"
        self._reconcile()
        lots = owner._open_lots()
        if self.bonus_applied > 0:
            lots.filtered(lambda l: l.kind == "bonus")._spend(self.bonus_applied, "bill", bill=self, client=self.client_id)
        if self.paid_use > 0:
            for lot, take in lots.filtered(lambda l: l.kind == "paid")._spend(self.paid_use, "bill", bill=self, client=self.client_id):
                lot._settle(self.invoice_id, take, self.branch_id)
        self.branch_id._stock_out(self._goods(), self.name, usage="customer")
        for line in self.line_ids:
            if line.kind in ("package", "membership"):
                (line.package_id or line.plan_id)._sell(line)
        Commission._from_bill(self)
        self._reward()

    def _goods(self):
        return [(l.product_id, l.quantity) for l in self.line_ids if l.kind == "product"]

    def _reward(self):
        """Credit back for this client, and thanks to whoever sent them."""
        branch, client, Credit = self.branch_id, self.client_id, self.env["salon.credit"]
        if branch.cashback_percent:
            base = sum(l.price_total for l in self._priced_lines())
            Credit._give_bonus(client, base * branch.cashback_percent / 100.0, "cashback", self.env._("Credit back from %s", self.name),
                               branch.cashback_days, bill_id=self.id)
        if branch.referral_bonus and client.referred_by_id and not client.referral_paid and self.amount_total > 0:
            client.referral_paid = True
            Credit._give_bonus(client.referred_by_id, branch.referral_bonus, "referral", self.env._("Thank you for sending %s", client.name),
                               branch.referral_days, bill_id=self.id)

    def action_reopen(self):
        """Correct a finished bill after its invoice was cancelled or credited: everything it did is undone."""
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only salon managers can reopen a bill."))
        for bill in self.sudo():
            if bill.state == "cancelled":
                bill.state = "draft"
                continue
            invoice = bill.invoice_id
            if invoice and invoice.state != "cancel" and invoice.payment_state != "reversed":
                raise UserError(self.env._("Cancel invoice %s or credit it in full first.", invoice.name))
            packages = self.env["salon.client.package"].sudo().search([("bill_line_id", "in", bill.line_ids.ids)])
            if any(p.left != p.sessions for p in packages):
                raise UserError(self.env._("Sessions of a package sold on %s were already used.", bill.name))
            given = self.env["salon.credit"].sudo().search([("bill_id", "=", bill.id)])
            if given.use_ids:
                raise UserError(self.env._("Credit given with %s was already used.", bill.name))
            packages.write({"cancelled": True})
            self.env["salon.membership"].sudo().search([("bill_line_id", "in", bill.line_ids.ids)]).write({"cancelled": True})
            if given.filtered(lambda l: l.reason == "referral"):
                bill.client_id.referral_paid = False
            given.unlink()
            bill.credit_use_ids.unlink()
            bill.commission_ids._take_back()
            bill.branch_id._stock_out(bill._goods(), self.env._("%s, back", bill.name), usage="customer", back=True)
            bill.write({"state": "draft", "invoice_id": False})
            bill.message_post(body=self.env._("Reopened. Credit, sessions, commission and products were put back."))


class SalonBillLine(models.Model):
    _name = "salon.bill.line"
    _description = "Bill Line"
    _order = "bill_id, sequence, id"
    _check_company_auto = True

    bill_id = fields.Many2one("salon.bill", required=True, ondelete="cascade", index=True, check_company=True)
    company_id = fields.Many2one(related="bill_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one(related="bill_id.branch_id", store=True)
    client_id = fields.Many2one(related="bill_id.client_id", store=True, index=True)
    bill_state = fields.Selection(related="bill_id.state", store=True, string="Status")
    date = fields.Datetime(related="bill_id.visit_at", store=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, string="Type", required=True, default="service")
    service_id = fields.Many2one("salon.service", check_company=True, ondelete="restrict", index=True)
    category_id = fields.Many2one(related="service_id.category_id", store=True)
    product_id = fields.Many2one("product.product", check_company=True, ondelete="restrict",
                                 domain="[('sale_ok', '=', True), ('type', '!=', 'service')]")
    package_id = fields.Many2one("salon.package", check_company=True, ondelete="restrict")
    plan_id = fields.Many2one("salon.membership.plan", string="Membership", check_company=True, ondelete="restrict")
    name = fields.Char(string="Description", compute="_compute_name", store=True, readonly=False, required=True, precompute=True)
    quantity = fields.Float(string="Qty", default=1.0, required=True, digits=compat.QTY_DIGITS)
    price_unit = fields.Monetary(string="Price", compute="_compute_price_unit", store=True, readonly=False, precompute=True)
    tax_ids = fields.Many2many("account.tax", string="Taxes", compute="_compute_tax_ids", store=True, readonly=False, precompute=True,
                               check_company=True, domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]")
    discount = fields.Float(string="Disc. %", digits="Discount")
    package_line_id = fields.Many2one("salon.client.package.line", string="From Package", check_company=True, index=True, ondelete="restrict")
    package_choice_ids = fields.Many2many("salon.client.package.line", compute="_compute_package_choice_ids")
    staff_id = fields.Many2one("salon.staff", string="Done or Sold By", check_company=True, index=True, ondelete="restrict")
    staff2_id = fields.Many2one("salon.staff", string="Second Person", check_company=True, ondelete="restrict")
    first_share = fields.Float(string="First Person's Share (%)", default=50.0, help="Used when two people did the service.")
    upsell = fields.Boolean(string="Upsell")
    sold_by_id = fields.Many2one("salon.staff", string="Upsold By", check_company=True)
    booking_line_id = fields.Many2one("salon.booking.line", readonly=True, ondelete="restrict", index="btree_not_null")
    before_unit = fields.Float(compute="_compute_units", store=True, digits=(16, 6))
    net_unit = fields.Float(string="Net Price", compute="_compute_units", store=True, digits=(16, 6))
    price_subtotal = fields.Monetary(string="Before Tax", compute="_compute_subtotal", store=True)
    price_total = fields.Monetary(string="Amount", compute="_compute_subtotal", store=True)

    compat.sql_constraints(locals(), (
        "numbers", "CHECK(quantity > 0 AND discount >= 0 AND discount <= 100 AND first_share >= 0 AND first_share <= 100)",
        "Quantities must be above zero, and percentages between 0 and 100."), (
        "booking_line_uniq", "unique(booking_line_id, bill_id)", "This service is already on the bill."))

    def _bill_product(self):
        self.ensure_one()
        source = {"service": self.service_id, "package": self.package_id, "membership": self.plan_id}.get(self.kind)
        return source.sudo().product_id if source is not None else self.product_id

    def _list_price(self):
        """The price without any favour, to see how much discount someone gives."""
        self.ensure_one()
        if self.kind == "service":
            return self.booking_line_id.price if self.booking_line_id else self.service_id._for_staff(self.staff_id)[0]
        if self.kind == "product":
            return self.product_id.sudo().with_company(self.company_id).lst_price
        return (self.package_id if self.kind == "package" else self.plan_id).price

    # One method per field: from Odoo 20, giving a value for one field leaves the others of the same method empty.
    def _item(self):
        self.ensure_one()
        field = {"service": "service_id", "product": "product_id", "package": "package_id", "membership": "plan_id"}.get(self.kind)
        return self[field] if field else None

    @api.depends("kind", "service_id", "product_id", "package_id", "plan_id")
    def _compute_name(self):
        for line in self:
            item = line._item()
            line.name = item.display_name if item else line.name or (self.env._("Tip") if line.kind == "tip" else "")

    @api.depends("kind", "service_id", "product_id", "package_id", "plan_id", "staff_id")
    def _compute_price_unit(self):
        for line in self:
            line.price_unit = line._list_price() if line._item() else line.price_unit or 0.0

    @api.depends("kind", "service_id", "product_id", "package_id", "plan_id")
    def _compute_tax_ids(self):
        for line in self:
            item = line._item()
            if item:
                taxes = item.sudo().taxes_id if line.kind == "product" else item.tax_ids
                company = line.company_id or line.bill_id.company_id or self.env.company
                line.tax_ids = taxes.filtered(lambda t: t.company_id == company)
            else:
                line.tax_ids = False if line.kind == "tip" else line.tax_ids

    @api.depends("service_id", "kind", "bill_id.client_id")
    def _compute_package_choice_ids(self):
        for line in self:
            client = (line.booking_line_id.client_id or line.bill_id.client_id)._origin
            fits = client and line.kind == "service" and line.service_id
            line.package_choice_ids = client._package_lines(line.service_id._origin) if fits else False

    @api.onchange("kind")
    def _onchange_kind(self):
        keep = {"service": "service_id", "product": "product_id", "package": "package_id", "membership": "plan_id"}.get(self.kind)
        for name in ("service_id", "product_id", "package_id", "plan_id"):
            if name != keep:
                self[name] = False
        if self.kind == "tip":
            self.product_id = self.env.ref("scidecs_salon.product_tip")

    @api.depends("quantity", "price_unit", "discount", "package_line_id", "kind", "bill_id.offer_id", "bill_id.bonus_use", "bill_id.client_id",
                 "bill_id.visit_at", "bill_id.line_ids.quantity", "bill_id.line_ids.price_unit", "bill_id.line_ids.discount", "bill_id.line_ids.kind",
                 "bill_id.line_ids.package_line_id", "bill_id.line_ids.tax_ids", "bill_id.line_ids.service_id", "bill_id.line_ids.product_id")
    def _compute_units(self):
        for bill in self.bill_id:
            before, after = bill._units()
            for line in bill.line_ids:
                line.before_unit, line.net_unit = before[line], after[line]
        for line in self.filtered(lambda l: not l.bill_id):
            line.before_unit = line.net_unit = line.price_unit

    @api.depends("quantity", "net_unit", "tax_ids", "bill_id.tax_mode")
    def _compute_subtotal(self):
        for line in self:
            res = compat.compute_taxes(line.tax_ids, line.net_unit, line.currency_id or line.env.company.currency_id, line.quantity,
                                       line._bill_product(), line.bill_id.partner_id, line.bill_id.tax_mode)
            line.price_subtotal, line.price_total = res["total_excluded"], res["total_included"]

    def _invoice_text(self):
        self.ensure_one()
        text = self.name
        if self.package_line_id:
            text += "\n" + self.env._("Session from package %s", self.package_line_id.client_package_id.name)
        elif self.currency_id.compare_amounts(self.price_unit, self.net_unit) > 0:
            why = [self.bill_id.discount_note] if self.kind in ("service", "product") and self.bill_id.discount_note else []
            why += [self.env._("discount")] if self.discount else []
            why += [self.env._("bonus credit")] if self.bill_id.bonus_applied and self.kind in ("service", "product") else []
            text += "\n" + self.env._("Normal price %(price)s, less %(why)s", price=self.bill_id.branch_id._money(self.price_unit), why=", ".join(why) or self.env._("discount"))
        return text

    # ------------------------------------------------------------------ rules
    @api.constrains("kind", "service_id", "product_id", "package_id", "plan_id", "quantity", "price_unit")
    def _check_line(self):
        for line in self:
            if not line._bill_product():
                raise ValidationError(self.env._("Choose what is sold on every line."))
            if line.price_unit < 0:
                raise ValidationError(self.env._("Prices can't be negative. Use the discount."))
            if line.kind in ("package", "membership") and line.quantity != int(line.quantity):
                raise ValidationError(self.env._("Sell whole packages and memberships."))
            if line.kind == "product" and line.product_id.type == "service":
                raise ValidationError(self.env._("%s is a service, not a product.", line.product_id.display_name))

    @api.constrains("package_line_id", "service_id", "quantity")
    def _check_package(self):
        for line in self.filtered("package_line_id"):
            package = line.sudo().package_line_id
            person = line.booking_line_id.client_id or line.client_id
            owner = package.client_package_id.client_id
            if (line.kind != "service" or line.service_id not in package.service_ids or line.quantity != int(line.quantity)
                    or (owner != person and (owner not in person._package_people() or not package.client_package_id.package_id.shareable))
                    or not package.client_package_id._usable(line.branch_id._local(line.date).date())):
                raise ValidationError(self.env._("This package can't be used for %s.", line.name))

    def _guard(self):
        """Reception gives discounts up to the limit of the branch; more needs a manager."""
        if self.env.su or self.env.user.has_group(MANAGER):
            return
        for line in self.filtered(lambda l: l.kind not in ("tip", "fee")):
            normal = line._list_price()
            if normal > 0 and (1 - line.price_unit / normal * (1 - line.discount / 100.0)) * 100 > line.branch_id.discount_limit + 0.005:
                raise AccessError(self.env._("You may give up to %(limit)s%% off. Ask a manager for more on %(item)s.",
                                             limit=line.branch_id.discount_limit, item=line.name))

    OWN = {"before_unit", "net_unit", "price_subtotal", "price_total", "booking_line_id"}

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("kind") == "tip" and not vals.get("product_id"):
                vals["product_id"] = self.env.ref("scidecs_salon.product_tip").id
            if not self.env.su:
                for key in self.OWN:
                    vals.pop(key, None)
                if vals.get("kind") == "fee":
                    raise AccessError(self.env._("Use Charge Fee on the booking."))
        lines = super().create(vals_list)
        lines.bill_id._check_open()
        lines._guard()
        return lines

    def write(self, vals):
        if not self.env.su:
            if self.OWN & set(vals) or "bill_id" in vals:
                raise AccessError(self.env._("Use the buttons on the bill."))
            self.bill_id._check_open()
        res = super().write(vals)
        if {"price_unit", "discount", "service_id", "product_id", "package_id", "plan_id", "staff_id", "kind", "tax_ids"} & set(vals):
            self._guard()
        return res

    def unlink(self):
        self.bill_id._check_open()
        return super().unlink()
