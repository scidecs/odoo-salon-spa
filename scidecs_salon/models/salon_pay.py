# -*- coding: utf-8 -*-
import calendar
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

from . import compat

SOLD = [("service", "Services"), ("product", "Products"), ("package", "Packages"), ("membership", "Memberships"), ("topup", "Top-ups"), ("tip", "Tips"),
        ("upsell", "Upselling")]


class SalonPayPlan(models.Model):
    """How someone is paid. One plan can serve many people; the salary is set per person."""
    _name = "salon.pay.plan"
    _description = "Pay Plan"
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    terms = fields.Selection([("salary", "Fixed Salary"), ("both", "Salary and Commission"), ("commission", "Commission Only"),
                              ("share", "Share of Revenue"), ("rent", "Rents a Chair")], required=True, default="both")
    share = fields.Float(string="Share of Service Revenue (%)", default=40.0)
    rent = fields.Monetary(string="Monthly Chair Rent")
    after_materials = fields.Boolean(string="Take Off Material Cost First", help="Commission on services is worked out after the cost of the materials used.")
    minimum = fields.Monetary(string="At Least per Month", help="If salary and commission together are lower, the difference is added.")
    upsell_percent = fields.Float(string="Extra for Upselling (%)", help="On top, for services and products marked as upsell.")
    tip_percent = fields.Float(string="Share of Tips (%)", default=100.0)
    rule_ids = fields.One2many("salon.pay.rule", "plan_id", string="Commission", copy=True,
                               help="The most exact line counts: service, then category, then all services.")
    slab_ids = fields.One2many("salon.pay.slab", "plan_id", string="Monthly Steps", copy=True)
    slab_mode = fields.Selection(string="How It Counts", selection=[("whole", "The step's rate counts for all services of the month"),
                                  ("above", "Extra rate only for the part above each step")], default="whole", required=True)
    staff_ids = fields.One2many("salon.staff", "plan_id", string="People")

    @api.constrains("share", "upsell_percent", "tip_percent", "rent", "minimum")
    def _check_plan(self):
        for plan in self:
            if any(not 0 <= v <= 100 for v in (plan.share, plan.upsell_percent, plan.tip_percent)) or plan.rent < 0 or plan.minimum < 0:
                raise ValidationError(self.env._("Percentages go from 0 to 100, and amounts can't be negative."))

    def _rule_for(self, line):
        """The commission line that fits a bill line best."""
        self.ensure_one()
        rules = self.rule_ids
        if line.kind == "service":
            return (rules.filtered(lambda r: r.applies == "service" and line.service_id in r.service_ids)
                    or rules.filtered(lambda r: r.applies == "category" and line.service_id.category_id in r.category_ids)
                    or rules.filtered(lambda r: r.applies == "services"))[:1]
        if line.kind == "product":
            return (rules.filtered(lambda r: r.applies == "product" and line.product_id in r.product_ids)
                    or rules.filtered(lambda r: r.applies == "products"))[:1]
        return rules.filtered(lambda r: r.applies == line.kind)[:1]


class SalonPayRule(models.Model):
    _name = "salon.pay.rule"
    _description = "Commission Line"
    _order = "sequence, id"

    plan_id = fields.Many2one("salon.pay.plan", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    sequence = fields.Integer(default=10)
    applies = fields.Selection([("services", "All Services"), ("category", "Service Category"), ("service", "Single Services"), ("products", "All Products"),
                                ("product", "Single Products"), ("package", "Packages Sold"), ("membership", "Memberships Sold"), ("topup", "Top-ups Sold")],
                               string="On", required=True, default="services")
    category_ids = fields.Many2many("salon.service.category", string="Categories")
    service_ids = fields.Many2many("salon.service", string="Services")
    product_ids = fields.Many2many("product.product", string="Products", domain="[('type', '!=', 'service')]")
    pay = fields.Selection([("percent", "Percent"), ("fixed", "Amount Each")], required=True, default="percent")
    value = fields.Float(required=True)

    @api.constrains("applies", "category_ids", "service_ids", "product_ids", "value", "pay")
    def _check_rule(self):
        for rule in self:
            if rule.value < 0 or (rule.pay == "percent" and rule.value > 100):
                raise ValidationError(self.env._("Check the commission values."))
            needed = {"category": rule.category_ids, "service": rule.service_ids, "product": rule.product_ids}.get(rule.applies)
            if needed is not None and not needed:
                raise ValidationError(self.env._("Choose what the commission line is for."))


class SalonPaySlab(models.Model):
    _name = "salon.pay.slab"
    _description = "Monthly Commission Step"
    _order = "plan_id, amount"

    plan_id = fields.Many2one("salon.pay.plan", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="plan_id.currency_id")
    amount = fields.Monetary(string="Services per Month From", required=True)
    rate = fields.Float(string="Rate (%)", required=True)

    compat.sql_constraints(locals(), ("numbers", "CHECK(amount >= 0 AND rate >= 0 AND rate <= 100)", "Check the monthly steps."),
                           ("step_uniq", "unique(plan_id, amount)", "Two steps start at the same amount."))


class SalonCommission(models.Model):
    """One earning of one person from one bill line or top-up."""
    _name = "salon.commission"
    _description = "Commission"
    _order = "date desc, id desc"
    _check_company_auto = True

    staff_id = fields.Many2one("salon.staff", required=True, readonly=True, index=True, ondelete="restrict", check_company=True)
    user_id = fields.Many2one(related="staff_id.user_id", store=True, index=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one("salon.branch", readonly=True)
    date = fields.Date(required=True, readonly=True, index=True)
    kind = fields.Selection(SOLD, required=True, readonly=True)
    name = fields.Char(string="For", readonly=True)
    client_id = fields.Many2one("salon.client", readonly=True)
    bill_id = fields.Many2one("salon.bill", readonly=True, index=True, ondelete="restrict")
    bill_line_id = fields.Many2one("salon.bill.line", readonly=True, index=True, ondelete="set null")
    credit_id = fields.Many2one("salon.credit", readonly=True, ondelete="cascade")
    sales = fields.Monetary(string="Sales Before Tax", readonly=True)
    base = fields.Monetary(string="Counted", readonly=True, help="Sales, less material cost if the plan says so.")
    rate = fields.Char(readonly=True)
    amount = fields.Monetary(string="Earned", readonly=True)
    fixed = fields.Boolean(readonly=True, help="Paid as an amount each, so monthly steps don't change it.")
    statement_id = fields.Many2one("salon.pay.statement", readonly=True, index=True, ondelete="set null")

    @api.model
    def _from_bill(self, bill):
        day = bill.branch_id._today()
        for line in bill.line_ids:
            if line.kind == "fee":
                continue
            people = [(line.staff_id, 1.0)]
            if line.staff2_id and line.staff_id:
                people = [(line.staff_id, line.first_share / 100.0), (line.staff2_id, 1 - line.first_share / 100.0)]
            sales = line.package_line_id.sudo().value * line.quantity if line.package_line_id else line.price_subtotal
            cost = line.booking_line_id.sudo().material_cost if line.kind == "service" else 0.0
            for person, share in people:
                if person and share:
                    self._add(person, line, sales * share, cost * share, share, day)
            seller = line.sold_by_id or line.staff_id
            percent = seller.sudo().plan_id.upsell_percent if line.upsell and seller else 0.0
            if percent and sales:
                self._put(seller, "upsell", day, line, sales, sales, "%g%%" % percent, sales * percent / 100.0, True)

    def _add(self, person, line, sales, cost, share, day):
        plan = person.sudo().plan_id
        if line.kind == "tip":
            percent = plan.tip_percent if plan else 100.0
            return self._put(person, "tip", day, line, sales, sales, "%g%%" % percent, sales * percent / 100.0, True)
        base = max(sales - cost, 0.0) if plan.after_materials else sales
        amount, rate, fixed = 0.0, "", False
        if plan.terms in ("share", "rent") and line.kind == "service":
            amount, rate = base * plan.share / 100.0, "%g%%" % plan.share
        elif plan and plan.terms != "salary":
            rule = plan._rule_for(line)
            if rule.pay == "fixed":
                amount, rate, fixed = rule.value * line.quantity * share, plan.currency_id.symbol + " %g" % rule.value, True
            elif rule:
                amount, rate = base * rule.value / 100.0, "%g%%" % rule.value
        return self._put(person, line.kind, day, line, sales, base, rate, amount, fixed)

    def _put(self, person, kind, day, line, sales, base, rate, amount, fixed):
        return self.sudo().create({
            "staff_id": person.id, "branch_id": line.branch_id.id, "date": day, "kind": kind, "name": line.name, "client_id": line.client_id.id,
            "bill_id": line.bill_id.id, "bill_line_id": line.id, "sales": sales, "base": base, "rate": rate,
            "amount": line.currency_id.round(amount), "fixed": fixed})

    @api.model
    def _from_topup(self, credit, branch):
        plan = credit.staff_id.sudo().plan_id
        rule = plan.rule_ids.filtered(lambda r: r.applies == "topup")[:1] if plan and plan.terms != "salary" else False
        amount = 0.0
        if rule:
            amount = rule.value if rule.pay == "fixed" else credit.amount * rule.value / 100.0
        return self.sudo().create({
            "staff_id": credit.staff_id.id, "branch_id": branch.id, "date": credit.date, "kind": "topup", "name": credit.name,
            "client_id": credit.client_id.id, "credit_id": credit.id, "sales": credit.amount, "base": credit.amount,
            "rate": ("%g" if rule.pay == "fixed" else "%g%%") % rule.value if rule else "", "amount": credit.currency_id.round(amount), "fixed": True})

    def _take_back(self):
        """Undo earnings of a reopened bill. What was already paid out is taken off the next statement."""
        for rec in self.sudo():
            if rec.statement_id.state in ("confirmed", "paid"):
                rec.copy({"sales": -rec.sales, "base": -rec.base, "amount": -rec.amount, "statement_id": False, "bill_id": False, "bill_line_id": False,
                          "date": rec.branch_id._today(), "name": self.env._("Taken back: %s", rec.name)})
                rec.write({"bill_id": False, "bill_line_id": False})
            else:
                rec.unlink()


class SalonTarget(models.Model):
    """A monthly goal for a person, or for a branch as a team, with a reward for each step reached."""
    _name = "salon.target"
    _description = "Target"
    _order = "date_from desc, staff_id"
    _check_company_auto = True

    staff_id = fields.Many2one("salon.staff", string="Person", required=True, check_company=True, index=True, ondelete="cascade")
    user_id = fields.Many2one(related="staff_id.user_id", store=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date_from = fields.Date(string="From", required=True, default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(string="To", required=True, default=lambda self: fields.Date.context_today(self) + relativedelta(day=31))
    measure = fields.Selection([("service", "Service Sales"), ("product", "Product Sales"), ("sales", "All Sales"), ("plans", "Packages and Memberships Sold"),
                                ("upsell", "Upselling"), ("clients", "Clients Served"), ("team", "Sales of the Whole Branch")], required=True, default="service")
    branch_id = fields.Many2one("salon.branch", check_company=True, help="For the branch target; empty means all branches.")
    goal = fields.Float(required=True)
    reached = fields.Float(compute="_compute_reached")
    percent = fields.Float(string="Reached (%)", compute="_compute_reached")
    step_ids = fields.One2many("salon.target.step", "target_id", string="Rewards", copy=True)
    reward = fields.Monetary(compute="_compute_reached")

    @api.constrains("goal", "date_from", "date_to")
    def _check_target(self):
        for rec in self:
            if rec.goal <= 0 or rec.date_from > rec.date_to:
                raise ValidationError(self.env._("A target needs a goal above zero and a period."))

    @api.depends("staff_id", "measure", "date_from")
    def _compute_display_name(self):
        labels = dict(self._fields["measure"]._description_selection(self.env))
        for rec in self:
            month = format_date(self.env, rec.date_from, date_format="MMMM yyyy") if rec.date_from else ""
            rec.display_name = ", ".join(filter(None, [rec.staff_id.name, labels.get(rec.measure), month]))

    @api.depends("staff_id", "date_from", "date_to", "measure", "goal", "branch_id", "step_ids.percent", "step_ids.reward", "step_ids.kind")
    def _compute_reached(self):
        kinds = {"service": ("service",), "product": ("product",), "sales": ("service", "product"), "plans": ("package", "membership"),
                 "upsell": ("upsell",), "clients": ("service",), "team": ("service", "product")}
        for rec in self:
            domain = [("date", ">=", rec.date_from), ("date", "<=", rec.date_to), ("kind", "in", kinds.get(rec.measure, ())), ("company_id", "=", rec.company_id.id)]
            if rec.measure != "team":
                domain.append(("staff_id", "=", rec.staff_id._origin.id))
            elif rec.branch_id:
                domain.append(("branch_id", "=", rec.branch_id.id))
            entries = self.env["salon.commission"].sudo().search(domain) if rec.date_from and rec.date_to else self.env["salon.commission"]
            if rec.measure == "clients":
                rec.reached = len({(e.client_id.id, e.date) for e in entries if e.sales >= 0 and e.bill_id})
            else:
                rec.reached = sum(entries.mapped("sales"))
            rec.percent = rec.reached / rec.goal * 100.0 if rec.goal else 0.0
            step = rec.step_ids.filtered(lambda s: rec.percent + 0.00001 >= s.percent).sorted("percent")[-1:]
            rec.reward = 0.0 if not step else step.reward if step.kind == "amount" else rec.reached * step.reward / 100.0

    def action_next_month(self):
        """Copy these targets to the following month."""
        new = self.browse()
        for rec in self:
            start = rec.date_from + relativedelta(months=1)
            new |= rec.copy({"date_from": start, "date_to": start + relativedelta(day=31) if rec.date_from.day == 1 else rec.date_to + relativedelta(months=1)})
        return {"type": "ir.actions.act_window", "name": self.env._("Targets"), "res_model": "salon.target", "view_mode": "list,form", "domain": [("id", "in", new.ids)]}


class SalonTargetStep(models.Model):
    _name = "salon.target.step"
    _description = "Target Reward"
    _order = "target_id, percent"

    target_id = fields.Many2one("salon.target", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="target_id.company_id", store=True, index=True)
    percent = fields.Float(string="From %", help="Percent of the goal.", required=True, default=100.0)
    kind = fields.Selection([("amount", "Amount"), ("percent", "Percent of Sales")], required=True, default="amount")
    reward = fields.Float(required=True)

    compat.sql_constraints(locals(), ("numbers", "CHECK(percent > 0 AND reward >= 0)", "Check the rewards."))


class SalonStatement(models.Model):
    """What someone earned in a period: salary, commission, steps, targets, tips, less rent."""
    _name = "salon.pay.statement"
    _description = "Pay Statement"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, staff_id"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    staff_id = fields.Many2one("salon.staff", string="Person", required=True, check_company=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one("salon.branch", string="Branch", compute="_compute_branch_id", store=True, readonly=False, check_company=True)
    date_from = fields.Date(string="From", required=True, default=lambda self: fields.Date.context_today(self) + relativedelta(months=-1, day=1))
    date_to = fields.Date(string="To", required=True, default=lambda self: fields.Date.context_today(self) + relativedelta(months=-1, day=31))
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed"), ("paid", "Paid")], string="Status", default="draft", required=True, readonly=True, copy=False, tracking=True)
    line_ids = fields.One2many("salon.pay.statement.line", "statement_id", string="Earnings", copy=False)
    commission_ids = fields.One2many("salon.commission", "statement_id", string="Commission", readonly=True)
    advance_ids = fields.One2many("salon.advance", "statement_id", string="Advances", readonly=True)
    earned = fields.Monetary(compute="_compute_totals", store=True, tracking=True)
    advances = fields.Monetary(string="Already Paid as Advance", compute="_compute_totals", store=True)
    to_pay = fields.Monetary(compute="_compute_totals", store=True)
    move_id = fields.Many2one("account.move", string="Journal Entry", readonly=True, copy=False)
    payment_id = fields.Many2one("account.payment", readonly=True, copy=False)

    @api.depends("staff_id", "date_from", "date_to")
    def _compute_name(self):
        for rec in self:
            start, end = rec.date_from, rec.date_to
            if not start or not end:
                period = ""
            elif start.day == 1 and end == start + relativedelta(day=31):
                period = format_date(self.env, start, date_format="MMMM yyyy")
            else:
                period = "%s - %s" % (format_date(self.env, start), format_date(self.env, end))
            rec.name = ", ".join(filter(None, [rec.staff_id.name, period]))

    @api.depends("staff_id")
    def _compute_branch_id(self):
        for rec in self:
            rec.branch_id = rec.staff_id.branch_ids[:1]

    @api.depends("line_ids.amount", "advance_ids.amount")
    def _compute_totals(self):
        for rec in self:
            rec.earned = sum(rec.line_ids.mapped("amount"))
            rec.advances = sum(rec.advance_ids.mapped("amount"))
            rec.to_pay = rec.earned - rec.advances

    @api.constrains("staff_id", "date_from", "date_to")
    def _check_period(self):
        for rec in self:
            if rec.date_from > rec.date_to:
                raise ValidationError(self.env._("The period ends before it starts."))
            if self.search_count([("id", "!=", rec.id), ("staff_id", "=", rec.staff_id.id), ("date_from", "<=", rec.date_to), ("date_to", ">=", rec.date_from)]):
                raise ValidationError(self.env._("%s already has a statement for part of this period.", rec.staff_id.name))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        if any(rec.state != "draft" for rec in self):
            raise UserError(self.env._("Set the statement back to draft first."))

    def write(self, vals):
        if {"staff_id", "date_from", "date_to", "branch_id"} & set(vals) and any(rec.state != "draft" for rec in self):
            raise UserError(self.env._("Set the statement back to draft first."))
        return super().write(vals)

    def _months(self):
        """Months worked in the period, part months by days, from joining to leaving."""
        start = max(self.date_from, self.staff_id.date_joined or self.date_from)
        end = min(self.date_to, self.staff_id.date_left or self.date_to)
        months = 0.0
        while start <= end:
            days = calendar.monthrange(start.year, start.month)[1]
            stop = min(end, start.replace(day=days))
            months += ((stop - start).days + 1) / days
            start = stop + timedelta(days=1)
        return months

    @api.model
    def _calendar_months(self, start, end):
        out = []
        while start <= end:
            stop = min(end, start + relativedelta(day=31))
            out.append((start, stop))
            start = stop + timedelta(days=1)
        return out

    def action_calculate(self):
        """Work out every automatic line again. Lines added by hand stay."""
        for rec in self:
            if rec.state != "draft":
                raise UserError(self.env._("Set the statement back to draft first."))
            staff, plan = rec.staff_id, rec.staff_id.plan_id
            if not plan:
                raise UserError(self.env._("Give %s a pay plan first.", staff.name))
            rec.line_ids.filtered(lambda l: not l.by_hand).unlink()
            rec.commission_ids.sudo().write({"statement_id": False})
            rec.advance_ids.sudo().write({"statement_id": False})
            # Older earnings that no statement took yet come along, for example what was taken back after a refund.
            entries = self.env["salon.commission"].search([("staff_id", "=", staff.id), ("statement_id", "=", False), ("date", "<=", rec.date_to)])
            entries.sudo().write({"statement_id": rec.id})
            self.env["salon.advance"].search([("staff_id", "=", staff.id), ("statement_id", "=", False), ("date", "<=", rec.date_to)]).sudo().write({"statement_id": rec.id})
            months, lines = rec._months(), []

            def add(kind, name, amount):
                amount = rec.currency_id.round(amount)
                if amount:
                    lines.append({"statement_id": rec.id, "kind": kind, "name": name, "amount": amount, "sequence": len(lines) + 1})
                return amount

            regular = 0.0
            if plan.terms in ("salary", "both"):
                regular += add("salary", self.env._("Salary") if months == 1 else self.env._("Salary for %s months", "%g" % round(months, 2)), staff.salary * months)
            labels = dict(self.env["salon.commission"]._fields["kind"]._description_selection(self.env))
            for kind, label in labels.items():
                if kind == "tip":
                    continue
                part = entries.filtered(lambda e: e.kind == kind)
                regular += add("commission", self.env._("Share: %s", label) if plan.terms in ("share", "rent") else self.env._("Commission: %s", label), sum(part.mapped("amount")))
            if plan.slab_ids and plan.terms not in ("salary",):
                for start, stop in rec._calendar_months(rec.date_from, rec.date_to):
                    part = entries.filtered(lambda e: e.kind == "service" and start <= e.date <= stop and not e.fixed)
                    regular += add("slab", self.env._("Monthly step, %s", start.strftime("%m/%Y")), plan._slab_extra(sum(part.mapped("base")), sum(part.mapped("amount"))))
            if plan.minimum:
                add("minimum", self.env._("Up to the guaranteed minimum"), max(plan.minimum * months - regular, 0.0))
            for target in self.env["salon.target"].search([("staff_id", "=", staff.id), ("date_to", ">=", rec.date_from), ("date_to", "<=", rec.date_to)]):
                add("target", self.env._("Target: %(name)s, %(percent)s%% reached", name=dict(target._fields["measure"]._description_selection(self.env))[target.measure],
                                percent="%d" % target.percent), target.reward)
            add("tip", self.env._("Tips"), sum(entries.filtered(lambda e: e.kind == "tip").mapped("amount")))
            if plan.terms == "rent":
                add("rent", self.env._("Chair rent"), -plan.rent * months)
            self.env["salon.pay.statement.line"].create(lines)

    def action_confirm(self):
        """Book the earnings as an amount owed to the person."""
        for rec in self:
            if rec.state != "draft" or not rec.line_ids:
                raise UserError(self.env._("Calculate the statement first."))
            branch = rec.branch_id
            if not rec.currency_id.is_zero(rec.earned):
                account = branch.sudo().pay_account_id
                if not account:
                    raise UserError(self.env._("Choose the staff cost account of %s in Settings, Branches.", branch.name))
                partner = staff_partner = rec.staff_id._pay_partner()
                payable = staff_partner.with_company(rec.company_id).property_account_payable_id
                cost, owed = (rec.earned, 0.0) if rec.earned > 0 else (0.0, -rec.earned)
                move = self.env["account.move"].sudo().with_company(rec.company_id).create({
                    "move_type": "entry", "journal_id": branch._general_journal().id, "date": rec.date_to, "ref": rec.name, "line_ids": [
                        (0, 0, {"name": rec.name, "account_id": account.id, "partner_id": partner.id, "debit": cost, "credit": owed}),
                        (0, 0, {"name": rec.name, "account_id": payable.id, "partner_id": partner.id, "debit": owed, "credit": cost})]})
                move.action_post()
                rec.move_id = move
                rec._match(rec.advance_ids.sudo().payment_id)
            rec.state = "confirmed"

    def _match(self, payments):
        lines = (self.sudo().move_id.line_ids | payments._salon_party_line()).filtered(
            lambda l: l.account_id.account_type == "liability_payable" and not l.reconciled)
        for account in lines.account_id:
            todo = lines.filtered(lambda l: l.account_id == account)
            if any(l.balance > 0 for l in todo) and any(l.balance < 0 for l in todo):
                todo.reconcile()

    def action_pay(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Pay"), "res_model": "salon.staff.payment", "view_mode": "form", "target": "new",
                "context": {"default_statement_id": self.id}}

    def _pay(self, journal):
        self.ensure_one()
        if self.state != "confirmed":
            raise UserError(self.env._("Confirm the statement first."))
        if self.currency_id.compare_amounts(self.to_pay, 0) > 0:
            payment = self.branch_id._pay(self.staff_id._pay_partner(), self.to_pay, journal, self.name, inbound=False, supplier=True)
            self.payment_id = payment
            self._match(payment | self.advance_ids.sudo().payment_id)
        self.state = "paid"

    def action_draft(self):
        for rec in self:
            if rec.state != "confirmed":
                raise UserError(self.env._("Only a confirmed statement that is not paid can go back to draft."))
            if rec.move_id:
                move = rec.sudo().move_id
                move.line_ids.remove_move_reconcile()
                move.button_draft()
                move.button_cancel()
                rec.move_id = False
            rec.state = "draft"

    def action_print(self):
        return self.env.ref("scidecs_salon.report_statement").report_action(self)


class SalonPayPlanSteps(models.Model):
    _inherit = "salon.pay.plan"

    def _slab_extra(self, base, paid):
        """What the monthly steps add to the commission already worked out on services."""
        self.ensure_one()
        steps = self.slab_ids.sorted("amount")
        if self.slab_mode == "whole":
            step = steps.filtered(lambda s: s.amount <= base)[-1:]
            return max(base * step.rate / 100.0 - paid, 0.0) if step else 0.0
        extra = 0.0
        for i, step in enumerate(steps):
            top = steps[i + 1].amount if i + 1 < len(steps) else base
            extra += max(min(base, top) - step.amount, 0.0) * step.rate / 100.0
        return extra


class SalonStatementLine(models.Model):
    _name = "salon.pay.statement.line"
    _description = "Pay Statement Line"
    _order = "statement_id, sequence, id"

    statement_id = fields.Many2one("salon.pay.statement", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="statement_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    sequence = fields.Integer(default=100)
    kind = fields.Selection([("salary", "Salary"), ("commission", "Commission"), ("slab", "Monthly Step"), ("minimum", "Minimum"), ("target", "Target"),
                             ("tip", "Tips"), ("rent", "Rent"), ("other", "Other")], default="other", required=True, readonly=True)
    name = fields.Char(required=True)
    amount = fields.Monetary(required=True, help="Below zero for a deduction.")
    by_hand = fields.Boolean(compute="_compute_by_hand")

    @api.depends("kind")
    def _compute_by_hand(self):
        for line in self:
            line.by_hand = line.kind == "other"

    @api.constrains("amount", "name")
    def _check_draft(self):
        if any(line.statement_id.state != "draft" for line in self):
            raise UserError(self.env._("Set the statement back to draft first."))


class SalonAdvance(models.Model):
    _name = "salon.advance"
    _description = "Salary Advance"
    _order = "date desc, id desc"
    _check_company_auto = True

    staff_id = fields.Many2one("salon.staff", string="Person", required=True, readonly=True, check_company=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, readonly=True)
    amount = fields.Monetary(required=True, readonly=True)
    note = fields.Char()
    payment_id = fields.Many2one("account.payment", readonly=True, ondelete="restrict")
    statement_id = fields.Many2one("salon.pay.statement", readonly=True, ondelete="set null")

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(self.env._("The money was already paid. Correct it in accounting."))
