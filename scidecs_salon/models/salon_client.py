# -*- coding: utf-8 -*-
from datetime import timedelta
from urllib.parse import quote

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat
from .salon_staff import GENDERS


class SalonTag(models.Model):
    _name = "salon.tag"
    _description = "Client Tag"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class SalonFamily(models.Model):
    """People who share a payer, credit, packages or a membership: a family, friends or a company."""
    _name = "salon.family"
    _description = "Family or Group"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    kind = fields.Selection([("family", "Family"), ("friends", "Friends"), ("corporate", "Company")], required=True,
                            default="family")
    payer_id = fields.Many2one("salon.client", string="Payer", required=True, ondelete="restrict", check_company=True)
    member_ids = fields.One2many("salon.client", "family_id", string="Members")
    share_credit = fields.Boolean(string="Members Use the Payer's Credit", default=True)
    share_packages = fields.Boolean(string="Members Use Each Other's Packages", default=True)
    share_membership = fields.Boolean(string="Payer's Membership Covers Everyone")
    discount = fields.Float(string="Group Discount (%)")

    @api.constrains("discount", "payer_id", "member_ids")
    def _check_family(self):
        for family in self:
            if not 0 <= family.discount <= 100:
                raise ValidationError(self.env._("Percentages go from 0 to 100."))

    @api.model_create_multi
    def create(self, vals_list):
        families = super().create(vals_list)
        families._add_payer()
        return families

    def write(self, vals):
        res = super().write(vals)
        if "payer_id" in vals:
            self._add_payer()
        return res

    def _add_payer(self):
        for family in self:
            if family.payer_id.family_id != family:
                family.payer_id.family_id = family


class SalonClient(models.Model):
    _name = "salon.client"
    _description = "Client"
    _inherit = ["mail.thread", "mail.activity.mixin", "image.mixin"]
    _order = "name"
    _rec_names_search = ["name", "phone", "email"]
    _check_company_auto = True

    name = fields.Char(required=True, index="trigram", tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", string="Contact", readonly=True, copy=False, ondelete="restrict", index=True)
    phone = fields.Char(index=True)
    email = fields.Char()
    gender = fields.Selection(GENDERS)
    birthday = fields.Date()
    anniversary = fields.Date()
    branch_id = fields.Many2one("salon.branch", string="Usual Branch", check_company=True)
    tag_ids = fields.Many2many("salon.tag", string="Tags", check_company=True)
    staff_id = fields.Many2one("salon.staff", string="Preferred Stylist or Therapist", check_company=True)
    prefer_gender = fields.Selection([("female", "Female"), ("male", "Male")], string="Wants Staff Who Are")
    preferences = fields.Text(help="Pressure, music, drinks, quiet visit.")
    allergies = fields.Char(help="Shown in red on every booking.")
    health_notes = fields.Text(string="Health Notes", help="Pregnancy, blood pressure, recent surgery, skin conditions.")
    hair_notes = fields.Text(string="Hair and Skin")
    marketing_ok = fields.Boolean(string="Agreed to Messages")
    source = fields.Selection([("walk_in", "Walk-in"), ("referral", "Friend or Family"), ("google", "Google"),
                               ("social", "Social Media"), ("event", "Event"), ("other", "Other")], string="Found Us Through")
    referred_by_id = fields.Many2one("salon.client", string="Sent By", check_company=True)
    referral_paid = fields.Boolean(readonly=True, copy=False)
    family_id = fields.Many2one("salon.family", string="Family or Group", check_company=True, ondelete="set null", index=True)
    pay_later_limit = fields.Monetary(string="May Owe Up To", tracking=True,
                                      help="Reception can finish a bill with this much unpaid. 0: everything is paid at once.")
    formula_ids = fields.One2many("salon.formula", "client_id", string="Formulas")
    patch_ids = fields.One2many("salon.patch.test", "client_id", string="Patch Tests")
    booking_ids = fields.One2many("salon.booking", "client_id", string="Bookings")
    line_ids = fields.One2many("salon.booking.line", "client_id", string="Booked Services")
    bill_ids = fields.One2many("salon.bill", "client_id", string="Bills", groups="scidecs_salon.group_salon_reception")
    package_ids = fields.One2many("salon.client.package", "client_id", string="Packages")
    membership_ids = fields.One2many("salon.membership", "client_id", string="Memberships")
    credit_ids = fields.One2many("salon.credit", "client_id", string="Credit Entries")

    visit_count = fields.Integer(string="Visits", compute="_compute_visits", store=True)
    first_visit = fields.Datetime(compute="_compute_visits", store=True)
    last_visit = fields.Datetime(compute="_compute_visits", store=True)
    no_show_count = fields.Integer(string="No-shows", compute="_compute_visits", store=True)
    due_date = fields.Date(string="Due Again", compute="_compute_visits", store=True)
    spent = fields.Monetary(string="Spent", compute="_compute_spent")
    owes = fields.Monetary(string="Owes", compute="_compute_spent")
    credit_paid = fields.Monetary(string="Paid Credit", compute="_compute_credit")
    credit_bonus = fields.Monetary(string="Bonus Credit", compute="_compute_credit")
    credit_total = fields.Monetary(string="Credit", compute="_compute_credit")
    duplicate_count = fields.Integer(compute="_compute_duplicate_count")
    membership_id = fields.Many2one("salon.membership", string="Membership", compute="_compute_membership_id")
    is_manager = fields.Boolean(compute="_compute_is_manager")

    # ------------------------------------------------------------------ the contact behind the client
    @api.model_create_multi
    def create(self, vals_list):
        clients = super().create(vals_list)
        for client in clients.sudo().filtered(lambda c: not c.partner_id):
            client.partner_id = self.env["res.partner"].sudo().create({
                "name": client.name, "phone": client.phone, "email": client.email, "company_id": client.company_id.id})
        return clients

    def write(self, vals):
        res = super().write(vals)
        same = {k: vals[k] for k in ("name", "phone", "email") if k in vals}
        if same:
            self.sudo().partner_id.write(same)
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        for client in self.sudo():
            if client.booking_ids or client.credit_ids or client.package_ids or self.env["salon.bill"].sudo().search_count(
                    [("client_id", "=", client.id)]):
                raise UserError(self.env._("%s has bookings, bills or credit. Archive the client instead.", client.name))

    # ------------------------------------------------------------------ numbers
    @api.depends("line_ids.state", "line_ids.start", "line_ids.service_id", "bill_ids.state", "bill_ids.visit_at", "bill_ids.booking_id", "bill_ids.line_ids.service_id")
    def _compute_visits(self):
        for client in self:
            done = client.line_ids.filtered(lambda l: l.state == "done")
            # Walk-ins are billed without a booking and count as a visit when a service was done.
            walk_ins = client.bill_ids.filtered(lambda b: b.state == "done" and not b.booking_id and b.line_ids.service_id)
            moments = done.mapped("start") + walk_ins.mapped("visit_at")
            client.visit_count = len(done.booking_id) + len(walk_ins)
            client.first_visit = min(moments, default=False)
            client.last_visit = max(moments, default=False)
            client.no_show_count = len(client.line_ids.filtered(lambda l: l.state == "no_show").booking_id)
            latest = {}
            for service, moment in [(l.service_id, l.start) for l in done] + [(l.service_id, b.visit_at) for b in walk_ins for l in b.line_ids]:
                if service.repeat_days:
                    due = moment.date() + timedelta(days=service.repeat_days)
                    latest[service] = max(due, latest.get(service, due))
            client.due_date = min(latest.values(), default=False)

    def _compute_spent(self):
        bills = self.env["salon.bill"].sudo().search([("client_id", "in", self.ids), ("state", "=", "done")])
        for client in self:
            mine = bills.filtered(lambda b: b.client_id == client)
            client.spent = sum(mine.mapped("amount_total"))
            client.owes = sum(mine.mapped("balance"))

    def _compute_credit(self):
        for client in self:
            lots = client._credit_owner().sudo()._open_lots()
            client.credit_paid = sum(lots.filtered(lambda l: l.kind == "paid").mapped("left"))
            client.credit_bonus = sum(lots.filtered(lambda l: l.kind == "bonus").mapped("left"))
            client.credit_total = client.credit_paid + client.credit_bonus

    @api.depends("phone")
    def _compute_duplicate_count(self):
        for client in self:
            digits = "".join(c for c in client.phone or "" if c.isdigit())[-10:]
            client.duplicate_count = self.search_count([
                ("phone", "=", client.phone), ("company_id", "=", client.company_id.id),
                ("id", "!=", client._origin.id or 0)]) if len(digits) >= 6 else 0

    @api.depends_context("uid")
    def _compute_is_manager(self):
        self.is_manager = self.env.user.has_group("scidecs_salon.group_salon_manager")

    def _compute_membership_id(self):
        for client in self:
            client.membership_id = client._membership()

    # ------------------------------------------------------------------ family sharing
    def _credit_owner(self):
        """Whose credit this client spends: the payer's when the family shares it."""
        self.ensure_one()
        family = self.sudo().family_id
        return family.payer_id.with_env(self.env) if family.active and family.share_credit else self

    def _open_lots(self):
        self.ensure_one()
        today = (self.branch_id or self.env["salon.branch"].sudo()._get(self.company_id))._today()
        return self.credit_ids.filtered(lambda l: l.left > 0 and (not l.expiry or l.expiry >= today)).sorted(
            lambda l: (l.expiry or fields.Date.to_date("9999-12-31"), l.id))

    def _membership(self, day=None):
        self.ensure_one()
        day = day or (self.branch_id or self.env["salon.branch"].sudo()._get(self.company_id))._today()
        people = self.sudo()
        family = people.family_id
        if family.active and family.share_membership:
            people |= family.payer_id
        found = people.membership_ids.filtered(lambda m: not m.cancelled and m.date_from <= day <= m.date_to)
        return found.sorted(lambda m: m.plan_id.service_discount, reverse=True)[:1].with_env(self.env)

    def _package_people(self):
        self.ensure_one()
        family = self.sudo().family_id
        return family.member_ids if family.active and family.share_packages else self.sudo()

    def _package_lines(self, service=None, day=None):
        """Open package sessions this client may use, the ones that end first in front."""
        self.ensure_one()
        day = day or (self.branch_id or self.env["salon.branch"].sudo()._get(self.company_id))._today()
        lines = self._package_people().package_ids.filtered(
            lambda p: p._usable(day) and (p.client_id == self or p.package_id.shareable)).line_ids
        lines = lines.filtered(lambda l: l.left > 0 and (not service or service in l.service_ids))
        return lines.sorted(lambda l: (l.client_package_id.client_id != self, l.client_package_id.expiry
                                       or fields.Date.to_date("9999-12-31"), l.id))

    def _patch_ok(self, service, day):
        self.ensure_one()
        return not service.patch_days or any(
            p.result == "ok" and p.date <= day <= p.date + timedelta(days=service.patch_days)
            and (not p.category_id or p.category_id == service.category_id) for p in self.sudo().patch_ids)

    # ------------------------------------------------------------------ buttons
    def _open(self, name, model, domain, **context):
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "list,form",
                "domain": domain, "context": context}

    def action_view_visits(self):
        return self._open(self.env._("Visits"), "salon.booking", [("client_id", "=", self.id)], default_client_id=self.id)

    def action_view_bills(self):
        return self._open(self.env._("Bills"), "salon.bill", [("client_id", "=", self.id)], default_client_id=self.id)

    def action_view_credit(self):
        return self._open(self.env._("Credit"), "salon.credit", [("client_id", "=", self._credit_owner().id)], create=False)

    def action_view_duplicates(self):
        return self._open(self.env._("Same Phone Number"), "salon.client", [("phone", "=", self.phone)])

    def action_book(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Booking"), "res_model": "salon.book",
                "view_mode": "form", "target": "new", "context": {"default_client_id": self.id}}

    def action_topup(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Add Credit"), "res_model": "salon.topup",
                "view_mode": "form", "target": "new", "context": {"default_client_id": self._credit_owner().id}}

    def action_new_bill(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Bill"), "res_model": "salon.bill",
                "view_mode": "form", "context": {"default_client_id": self.id}}

    def action_whatsapp(self):
        """Open WhatsApp with this number. Nothing is sent by Odoo."""
        self.ensure_one()
        return self._whatsapp(self.env._("Hello %s,", self.name))

    def _whatsapp(self, text):
        digits = "".join(c for c in self.phone or "" if c.isdigit())
        if len(digits) < 8:
            raise UserError(self.env._("Enter the phone number of %s with its country code first.", self.name))
        if not (self.phone or "").strip().startswith(("+", "00")) and len(digits) == 10:
            digits = str(self.company_id.country_id.phone_code or "") + digits
        return {"type": "ir.actions.act_url", "target": "new",
                "url": "https://wa.me/%s?text=%s" % (digits[2:] if digits.startswith("00") else digits, quote(text))}


class SalonFormula(models.Model):
    _name = "salon.formula"
    _description = "Colour or Treatment Formula"
    _order = "date desc, id desc"

    client_id = fields.Many2one("salon.client", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="client_id.company_id", store=True, index=True)
    date = fields.Date(required=True, default=lambda self: compat.today(self))
    service_id = fields.Many2one("salon.service", ondelete="set null")
    staff_id = fields.Many2one("salon.staff", ondelete="set null")
    formula = fields.Text(required=True, help="For example: 6.3 with 7.1, 1:1, 20 vol, 35 minutes.")
    result = fields.Char()


class SalonPatchTest(models.Model):
    _name = "salon.patch.test"
    _description = "Patch Test"
    _order = "date desc, id desc"

    client_id = fields.Many2one("salon.client", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="client_id.company_id", store=True, index=True)
    date = fields.Date(required=True, default=lambda self: compat.today(self))
    category_id = fields.Many2one("salon.service.category", string="For", help="Empty: all services.")
    product = fields.Char(string="Product Tested")
    result = fields.Selection([("ok", "No Reaction"), ("reaction", "Reaction")], required=True, default="ok")
    staff_id = fields.Many2one("salon.staff", string="Done By")
