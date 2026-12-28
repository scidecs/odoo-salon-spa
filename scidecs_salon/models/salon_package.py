# -*- coding: utf-8 -*-
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat


class SalonPackage(models.Model):
    """Several sessions sold together, for example 10 massages, or 5 facials with 1 free."""
    _name = "salon.package"
    _description = "Package"
    _inherit = ["salon.product.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    description = fields.Text()
    valid_days = fields.Integer(string="Valid For (days)", default=365, help="0: no end date.")
    shareable = fields.Boolean(string="Family May Use It", default=True)
    line_ids = fields.One2many("salon.package.line", "package_id", string="Sessions", copy=True)
    normal_price = fields.Monetary(string="Bought One by One", compute="_compute_normal_price")
    saving = fields.Monetary(compute="_compute_normal_price")

    @api.depends("line_ids.sessions", "line_ids.service_ids.price", "price")
    def _compute_normal_price(self):
        for package in self:
            package.normal_price = sum(line._list_value() for line in package.line_ids)
            package.saving = package.normal_price - package.price

    def _sell(self, bill_line):
        """Open the package for the client of a finished bill."""
        self.ensure_one()
        bill = bill_line.bill_id
        today = bill.branch_id._today()
        weights = [(line, line._list_value()) for line in self.line_ids]
        if not weights:
            raise UserError(self.env._("Package %s has no sessions.", self.name))
        total = sum(w for _line, w in weights)
        sessions = sum(line.sessions for line in self.line_ids)
        value = bill_line.price_subtotal / (bill_line.quantity or 1)
        records = self.env["salon.client.package"]
        for _i in range(int(bill_line.quantity)):
            records |= self.env["salon.client.package"].sudo().create({
                "package_id": self.id, "client_id": bill.client_id.id, "bill_line_id": bill_line.id, "date": today,
                "expiry": today + timedelta(days=self.valid_days) if self.valid_days else False,
                "line_ids": [(0, 0, {
                    "service_ids": [(6, 0, line.service_ids.ids)], "sessions": line.sessions,
                    # What one session is worth, for commission: its share of the price paid.
                    "value": value * (w / total if total else line.sessions / sessions) / line.sessions}) for line, w in weights]})
        return records


class SalonPackageLine(models.Model):
    _name = "salon.package.line"
    _description = "Package Sessions"

    package_id = fields.Many2one("salon.package", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="package_id.company_id", store=True, index=True)
    service_ids = fields.Many2many("salon.service", string="Service", required=True, help="Several services: the client chooses one each time.")
    sessions = fields.Integer(required=True, default=1)

    @api.constrains("sessions", "service_ids")
    def _check_line(self):
        for line in self:
            if line.sessions < 1 or not line.service_ids:
                raise ValidationError(self.env._("Choose a service and at least one session."))

    def _list_value(self):
        return self.sessions * max(self.service_ids.mapped("price"), default=0.0)


class SalonClientPackage(models.Model):
    _name = "salon.client.package"
    _description = "Client Package"
    _order = "expiry, id"
    _check_company_auto = True

    name = fields.Char(related="package_id.name")
    package_id = fields.Many2one("salon.package", required=True, readonly=True, ondelete="restrict", check_company=True)
    client_id = fields.Many2one("salon.client", required=True, readonly=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one(related="package_id.company_id", store=True, index=True)
    bill_line_id = fields.Many2one("salon.bill.line", readonly=True, ondelete="set null", index=True)
    bill_id = fields.Many2one(related="bill_line_id.bill_id", string="Bill", store=True)
    date = fields.Date(string="Bought On", required=True, readonly=True)
    expiry = fields.Date(string="Valid Until")
    cancelled = fields.Boolean(readonly=True)
    line_ids = fields.One2many("salon.client.package.line", "client_package_id", string="Session Lines", readonly=True)
    sessions = fields.Integer(compute="_compute_sessions", store=True)
    left = fields.Integer(compute="_compute_sessions", store=True)
    state = fields.Selection([("active", "Active"), ("used", "Used Up"), ("expired", "Expired"), ("cancelled", "Cancelled")], string="Status",
                             compute="_compute_state")

    @api.depends("line_ids.sessions", "line_ids.left")
    def _compute_sessions(self):
        for rec in self:
            rec.sessions = sum(rec.line_ids.mapped("sessions"))
            rec.left = sum(rec.line_ids.mapped("left"))

    @api.depends("left", "expiry", "cancelled")
    def _compute_state(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.state = ("cancelled" if rec.cancelled else "used" if not rec.left
                         else "expired" if rec.expiry and rec.expiry < today else "active")

    def _usable(self, day):
        self.ensure_one()
        return not self.cancelled and (not self.expiry or self.expiry >= day)


class SalonClientPackageLine(models.Model):
    _name = "salon.client.package.line"
    _description = "Client Package Sessions"

    client_package_id = fields.Many2one("salon.client.package", required=True, ondelete="cascade", index=True)
    client_id = fields.Many2one(related="client_package_id.client_id", store=True, index=True)
    company_id = fields.Many2one(related="client_package_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    service_ids = fields.Many2many("salon.service", string="Service")
    sessions = fields.Integer(required=True)
    value = fields.Float(digits=(16, 6), groups="scidecs_salon.group_salon_manager")
    use_ids = fields.One2many("salon.bill.line", "package_line_id", string="Used On")
    left = fields.Integer(compute="_compute_left", store=True)

    compat.sql_constraints(locals(), ("left_ok", "CHECK(\"left\" >= 0)", "This package has no sessions left for the service."))

    @api.depends("sessions", "use_ids.quantity", "use_ids.package_line_id", "use_ids.bill_state")
    def _compute_left(self):
        for line in self:
            line.left = line.sessions - int(sum(u.quantity for u in line.use_ids if u.bill_state != "cancelled"))

    def _compute_display_name(self):
        for line in self:
            line.display_name = self.env._("%(package)s: %(left)s of %(all)s left", package=line.client_package_id.name,
                                           left=line.left, all=line.sessions)


class SalonMembershipPlan(models.Model):
    _name = "salon.membership.plan"
    _description = "Membership Plan"
    _inherit = ["salon.product.mixin"]
    _order = "sequence, price"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    description = fields.Text(string="Benefits")
    months = fields.Integer(string="Length (months)", required=True, default=12)
    service_discount = fields.Float(string="Off Services (%)")
    product_discount = fields.Float(string="Off Products (%)")
    bonus = fields.Monetary(string="Credit on Joining")
    bonus_days = fields.Integer(string="Credit Valid For (days)", default=90)

    @api.constrains("months", "service_discount", "product_discount")
    def _check_plan(self):
        for plan in self:
            if plan.months < 1 or any(not 0 <= v <= 100 for v in (plan.service_discount, plan.product_discount)):
                raise ValidationError(self.env._("A membership lasts at least a month, and discounts go from 0 to 100%."))

    def _sell(self, bill_line):
        self.ensure_one()
        bill = bill_line.bill_id
        client, today = bill.client_id, bill.branch_id._today()
        ends = client.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.date_to >= today).mapped("date_to")
        start = max(ends) + timedelta(days=1) if ends else today
        membership = self.env["salon.membership"].sudo().create({
            "plan_id": self.id, "client_id": client.id, "bill_line_id": bill_line.id, "date_from": start,
            "date_to": start + relativedelta(months=self.months * int(bill_line.quantity)) - timedelta(days=1)})
        if self.bonus:
            self.env["salon.credit"]._give_bonus(client, self.bonus, "membership", self.name, self.bonus_days, bill_id=bill.id)
        return membership


class SalonMembership(models.Model):
    _name = "salon.membership"
    _description = "Membership"
    _order = "date_to desc, id desc"
    _check_company_auto = True

    plan_id = fields.Many2one("salon.membership.plan", required=True, readonly=True, ondelete="restrict", check_company=True)
    client_id = fields.Many2one("salon.client", required=True, readonly=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    bill_line_id = fields.Many2one("salon.bill.line", readonly=True, ondelete="set null", index=True)
    date_from = fields.Date(string="From", required=True)
    date_to = fields.Date(string="To", required=True)
    cancelled = fields.Boolean(readonly=True)
    state = fields.Selection([("next", "Starts Later"), ("active", "Active"), ("ended", "Ended"), ("cancelled", "Cancelled")], string="Status",
                             compute="_compute_state")

    @api.depends("date_from", "date_to", "cancelled")
    def _compute_state(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.state = ("cancelled" if rec.cancelled else "next" if rec.date_from and rec.date_from > today
                         else "ended" if rec.date_to and rec.date_to < today else "active")

    @api.depends("plan_id", "date_to")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = self.env._("%(plan)s until %(date)s", plan=rec.plan_id.name, date=fields.Date.to_string(rec.date_to))
