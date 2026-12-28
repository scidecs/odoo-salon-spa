# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import compat
from .salon_branch import ROOM_KINDS


class SalonProductMixin(models.AbstractModel):
    """Services, packages and memberships are billed through a product that the app keeps in step."""
    _name = "salon.product.mixin"
    _description = "Billed Through a Product"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    price = fields.Monetary(required=True)
    tax_ids = fields.Many2many("account.tax", string="Taxes", check_company=True,
                               default=lambda self: self.env.company.sudo().account_sale_tax_id,
                               domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]")
    product_id = fields.Many2one("product.product", string="Product", readonly=True, copy=False, ondelete="restrict",
                                 help="Set the income account and the HSN or SAC code here.")

    @api.constrains("price")
    def _check_price(self):
        for rec in self:
            if rec.price < 0:
                raise ValidationError(self.env._("The price of %s can't be negative.", rec.name))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_product()
        return records

    def write(self, vals):
        res = super().write(vals)
        if {"name", "price", "tax_ids", "active", "company_id"} & set(vals):
            self._sync_product()
        return res

    def _sync_product(self):
        # Salon managers need no product rights: the product mirrors a record they may change.
        for rec in self.sudo():
            vals = {"name": rec.name, "list_price": rec.price, "taxes_id": [(6, 0, rec.tax_ids.ids)], "active": rec.active}
            if rec.product_id:
                rec.product_id.with_company(rec.company_id).write(vals)
            else:
                rec.product_id = self.env["product.product"].sudo().with_company(rec.company_id).create(dict(
                    vals, type="service", sale_ok=True, purchase_ok=False, company_id=rec.company_id.id))


class SalonServiceCategory(models.Model):
    _name = "salon.service.category"
    _description = "Service Category"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection([("hair", "Hair"), ("beauty", "Beauty"), ("nails", "Nails"), ("spa", "Spa and Massage"),
                             ("other", "Other")], required=True, default="hair")
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class SalonService(models.Model):
    _name = "salon.service"
    _description = "Service"
    _inherit = ["salon.product.mixin"]
    _order = "category_id, sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    category_id = fields.Many2one("salon.service.category", required=True, check_company=True, ondelete="restrict", index=True)
    image_128 = fields.Image(max_width=256, max_height=256)
    description = fields.Text(string="What Is Included")
    advice = fields.Text(string="Not Advised When", help="Shown while booking, for example pregnancy or a skin condition.")
    minutes = fields.Integer(string="Minutes", required=True, default=30)
    set_after = fields.Integer(string="Setting Starts After (min)",
                               help="Colour or a mask needs time to work. The stylist is free during that time.")
    set_minutes = fields.Integer(string="Setting Time (min)")
    clean_minutes = fields.Integer(string="Cleaning After (min)", help="Keeps the room and the person free after the service.")
    staff_needed = fields.Selection([("1", "One person"), ("2", "Two people")], default="1", required=True)
    room_kind = fields.Selection(ROOM_KINDS, string="Needs")
    for_gender = fields.Selection([("all", "Everyone"), ("female", "Women"), ("male", "Men")], default="all", required=True)
    skill_ids = fields.Many2many("salon.skill", string="Skills Needed", check_company=True)
    grade_ids = fields.One2many("salon.service.grade", "service_id", string="Price by Grade", copy=True)
    material_ids = fields.One2many("salon.service.material", "service_id", string="Materials", copy=True)
    addon_ids = fields.Many2many("salon.service", "salon_service_addon_rel", "service_id", "addon_id", string="Offer With It",
                                 check_company=True, help="Suggested on the booking. Sales made from there count as upsell.")
    upgrade_id = fields.Many2one("salon.service", string="Upgrade To", check_company=True)
    repeat_days = fields.Integer(string="Due Again After (days)")
    patch_days = fields.Integer(string="Patch Test Valid For (days)", help="0: no patch test needed.")
    material_cost = fields.Monetary(compute="_compute_material_cost", groups="scidecs_salon.group_salon_manager")
    summary = fields.Char(compute="_compute_summary")

    @api.constrains("minutes", "set_after", "set_minutes", "clean_minutes", "upgrade_id", "addon_ids", "patch_days", "repeat_days")
    def _check_times(self):
        for rec in self:
            if not 0 < rec.minutes <= 720:
                raise ValidationError(self.env._("%s must take between 1 minute and 12 hours.", rec.name))
            if min(rec.set_after, rec.set_minutes, rec.clean_minutes, rec.patch_days, rec.repeat_days) < 0:
                raise ValidationError(self.env._("Times can't be negative."))
            if rec.set_minutes and rec.set_after + rec.set_minutes > rec.minutes:
                raise ValidationError(self.env._("The setting time of %s must end within its duration.", rec.name))
            if rec in rec.addon_ids or rec.upgrade_id == rec:
                raise ValidationError(self.env._("%s can't be offered with itself.", rec.name))

    @api.depends("material_ids.quantity", "material_ids.product_id")
    def _compute_material_cost(self):
        for rec in self:
            rec.material_cost = sum(m.quantity * m.product_id.sudo().with_company(rec.company_id).standard_price
                                    for m in rec.material_ids)

    @api.depends("minutes", "set_minutes")
    def _compute_summary(self):
        for rec in self:
            rec.summary = self.env._("%s min", rec.minutes)

    def action_add_to_booking(self):
        """Button on the suggestions of a booking."""
        self.ensure_one()
        booking = self.env["salon.booking"].browse(self.env.context.get("booking_id")).exists()
        booking.with_context(service_id=self.id).action_add_suggestions()

    def _for_staff(self, staff):
        """(price, minutes) of the service when this person does it."""
        self.ensure_one()
        line = self.grade_ids.filtered(lambda g: g.grade_id == staff.grade_id)[:1] if staff.grade_id else False
        if line:
            return line.price, line.minutes or self.minutes
        return self.price, self.minutes


class SalonServiceGrade(models.Model):
    _name = "salon.service.grade"
    _description = "Service Price by Grade"
    _order = "service_id, id"

    service_id = fields.Many2one("salon.service", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="service_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="service_id.currency_id")
    grade_id = fields.Many2one("salon.grade", required=True, ondelete="cascade")
    price = fields.Monetary(required=True)
    minutes = fields.Integer(string="Minutes", help="0: the normal duration.")

    compat.sql_constraints(locals(), (
        "grade_uniq", "unique(service_id, grade_id)", "This grade already has a price for the service."), (
        "positive", "CHECK(price >= 0 AND minutes >= 0)", "Prices and durations can't be negative."))


class SalonServiceMaterial(models.Model):
    _name = "salon.service.material"
    _description = "Material Used in a Service"
    _order = "service_id, id"

    service_id = fields.Many2one("salon.service", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="service_id.company_id", store=True, index=True)
    product_id = fields.Many2one("product.product", string="Material", required=True, ondelete="restrict",
                                 domain="[('type', '!=', 'service')]")
    quantity = fields.Float(required=True, default=1.0, digits=compat.QTY_DIGITS)
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")

    compat.sql_constraints(locals(), ("positive", "CHECK(quantity > 0)", "Enter how much of the material is used."))
