# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import compat
from .salon_branch import DAYS

ROLES = [("stylist", "Hair Stylist"), ("barber", "Barber"), ("beautician", "Beautician"), ("nails", "Nail Artist"),
         ("therapist", "Massage or Spa Therapist"), ("makeup", "Make-up Artist"), ("assistant", "Assistant"),
         ("reception", "Reception")]
GENDERS = [("female", "Female"), ("male", "Male"), ("other", "Other")]
MANAGER = "scidecs_salon.group_salon_manager"


class SalonGrade(models.Model):
    _name = "salon.grade"
    _description = "Staff Grade"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class SalonSkill(models.Model):
    _name = "salon.skill"
    _description = "Skill"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class SalonStaff(models.Model):
    """A stylist, therapist or other team member who can be booked and paid."""
    _name = "salon.staff"
    _description = "Stylist or Therapist"
    _inherit = ["mail.thread", "mail.activity.mixin", "image.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_ids = fields.Many2many("salon.branch", string="Branches", required=True, check_company=True,
                                  default=lambda self: self.env["salon.branch"]._get())
    user_id = fields.Many2one("res.users", string="Odoo User", help="Lets this person see their own calendar and earnings.")
    role = fields.Selection(ROLES, required=True, default="stylist")
    bookable = fields.Boolean(string="Takes Bookings", default=True)
    grade_id = fields.Many2one("salon.grade", string="Grade", check_company=True, help="Services can have a price per grade.")
    skill_ids = fields.Many2many("salon.skill", string="Skills", check_company=True)
    gender = fields.Selection(GENDERS)
    phone = fields.Char()
    email = fields.Char()
    languages = fields.Char()
    experience_years = fields.Integer(string="Years of Experience")
    certificates = fields.Text(string="Training and Certificates")
    bio = fields.Text(string="About")
    shift_ids = fields.One2many("salon.shift", "staff_id", string="Weekly Hours", copy=True,
                                help="Leave empty to follow the opening hours of the branch. "
                                     "Two lines on one day make a break between them.")
    time_off_ids = fields.One2many("salon.time.off", "staff_id", string="Time Off")

    # Pay, for managers only
    plan_id = fields.Many2one("salon.pay.plan", string="Pay Plan", groups=MANAGER, check_company=True, tracking=True)
    salary = fields.Monetary(string="Monthly Salary", groups=MANAGER, tracking=True)
    partner_id = fields.Many2one("res.partner", string="Paid To", groups=MANAGER, ondelete="restrict",
                                 help="Contact used in accounting for pay and advances. Created when first needed.")
    date_joined = fields.Date(groups=MANAGER)
    date_left = fields.Date(groups=MANAGER)

    compat.sql_constraints(locals(), (
        "user_uniq", "unique(user_id, company_id)", "This Odoo user already belongs to another team member."))

    def _pay_partner(self):
        self.ensure_one()
        staff = self.sudo()
        if not staff.partner_id:
            staff.partner_id = self.env["res.partner"].sudo().create({
                "name": staff.name, "phone": staff.phone, "email": staff.email, "company_id": staff.company_id.id})
        return staff.partner_id

    # ------------------------------------------------------------------ who can do what, and when
    def _can_do(self, service, gender=False):
        self.ensure_one()
        return self.bookable and service.skill_ids <= self.skill_ids and (not gender or self.gender == gender)

    def _windows(self, branch, day):
        """Working periods of a day as (start, end) in UTC, time off taken out."""
        self.ensure_one()
        shifts = self.shift_ids
        if shifts:
            hours = [(s.hour_from, s.hour_to) for s in shifts
                     if s.weekday == str(day.weekday()) and (not s.branch_id or s.branch_id == branch)]
        else:
            hours = [(branch.open_from, branch.open_to)] if branch._is_open(day) else []
        periods = [(branch._at(day, a), branch._at(day, b)) for a, b in sorted(hours)]
        for off in self.sudo().time_off_ids:
            periods = [piece for start, end in periods for piece in
                       ([(start, end)] if off.date_to <= start or off.date_from >= end else
                        [(a, b) for a, b in ((start, off.date_from), (off.date_to, end)) if a < b])]
        return periods

    def action_view_bookings(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "salon.booking.line",
                "view_mode": "calendar,list", "domain": [("staff_id", "=", self.id)]}


class SalonShift(models.Model):
    _name = "salon.shift"
    _description = "Weekly Working Hours"
    _order = "staff_id, weekday, hour_from"

    staff_id = fields.Many2one("salon.staff", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    branch_id = fields.Many2one("salon.branch", string="Branch", help="Empty: any branch of this person.")
    weekday = fields.Selection(DAYS, string="Day", required=True, default="0")
    hour_from = fields.Float(string="From", required=True, default=9.0)
    hour_to = fields.Float(string="To", required=True, default=18.0)

    @api.constrains("hour_from", "hour_to", "weekday", "staff_id")
    def _check_hours(self):
        for shift in self:
            if not 0 <= shift.hour_from < shift.hour_to <= 24:
                raise ValidationError(self.env._("Working hours must start before they end."))
            for other in shift.staff_id.shift_ids - shift:
                if other.weekday == shift.weekday and other.hour_from < shift.hour_to and other.hour_to > shift.hour_from:
                    raise ValidationError(self.env._("%s has overlapping hours on the same day.", shift.staff_id.name))


class SalonTimeOff(models.Model):
    _name = "salon.time.off"
    _description = "Time Off"
    _order = "date_from desc"

    staff_id = fields.Many2one("salon.staff", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="staff_id.company_id", store=True, index=True)
    date_from = fields.Datetime(string="From", required=True)
    date_to = fields.Datetime(string="To", required=True)
    reason = fields.Char()
    clash_count = fields.Integer(string="Bookings to Move", compute="_compute_clash_count")

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for off in self:
            if off.date_from >= off.date_to:
                raise ValidationError(self.env._("Time off must start before it ends."))
            if off.date_to - off.date_from > timedelta(days=366):
                raise ValidationError(self.env._("Time off can't be longer than a year."))

    @api.depends("staff_id", "date_from", "date_to")
    def _compute_clash_count(self):
        for off in self:
            off.clash_count = self.env["salon.booking.line"].search_count(off._clash_domain()) if (
                off.staff_id and off.date_from and off.date_to) else 0

    def _clash_domain(self):
        return ["|", ("staff_id", "in", self.staff_id.ids), ("staff2_id", "in", self.staff_id.ids),
                ("state", "in", ("confirmed", "arrived")), ("start", "<", self.date_to), ("end", ">", self.date_from)]

    def action_view_clashes(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Bookings to Move"), "res_model": "salon.booking.line",
                "view_mode": "list", "domain": self._clash_domain()}
