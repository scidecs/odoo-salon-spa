# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..models.salon_staff import GENDERS


class SalonBook(models.TransientModel):
    """Find a free time and book it in one window."""
    _name = "salon.book"
    _description = "New Booking"

    branch_id = fields.Many2one("salon.branch", required=True, default=lambda self: self.env["salon.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id")
    client_id = fields.Many2one("salon.client", string="Client", domain="[('company_id', '=', company_id)]")
    new_name = fields.Char(string="New Client")
    new_phone = fields.Char(string="Phone")
    new_gender = fields.Selection(GENDERS, string="Gender")
    service_ids = fields.Many2many("salon.service", string="Services", domain="[('company_id', '=', company_id)]")
    staff_id = fields.Many2one("salon.staff", string="With", domain="[('branch_ids', 'in', branch_id), ('bookable', '=', True)]",
                               help="Empty: anyone who can do it.")
    gender = fields.Selection([("female", "Female"), ("male", "Male")], string="Staff Must Be")
    day = fields.Date(required=True, default=lambda self: self.env["salon.branch"]._get()._today())
    start = fields.Datetime(help="Set when you clicked a free time on the day board.")
    source = fields.Selection(selection=lambda self: self.env["salon.booking"]._fields["source"]._description_selection(self.env), default="phone")
    note = fields.Char()
    waiting_id = fields.Many2one("salon.waiting")
    time_ids = fields.One2many("salon.book.time", "wizard_id", string="Free Times", compute="_compute_time_ids", store=True, readonly=False)
    info = fields.Char(compute="_compute_info")

    @api.onchange("client_id")
    def _onchange_client_id(self):
        if self.client_id:
            self.gender = self.client_id.prefer_gender
            if not self.staff_id and not self.start and self.client_id.staff_id.active:
                self.staff_id = self.client_id.staff_id

    @api.depends("service_ids", "client_id")
    def _compute_info(self):
        for rec in self:
            notes = []
            for service in rec.service_ids:
                if rec.client_id and rec.client_id._package_lines(service._origin):
                    notes.append(self.env._("%s: package session available", service.name))
                if service.patch_days and rec.client_id and not rec.client_id._patch_ok(service._origin, rec.day or fields.Date.today()):
                    notes.append(self.env._("%s: patch test needed", service.name))
            if rec.client_id.allergies:
                notes.append(self.env._("Allergies: %s", rec.client_id.allergies))
            rec.info = ". ".join(notes)

    @api.depends("branch_id", "service_ids", "staff_id", "gender", "day", "start")
    def _compute_time_ids(self):
        for rec in self:
            commands = [(5, 0, 0)]
            if rec.service_ids and rec.day and rec.branch_id:
                limit = 1 if rec.start else 80
                for start, plan in rec._times(limit):
                    commands.append((0, 0, {
                        "start": start, "clock": rec.branch_id._local(start).strftime("%H:%M"),
                        "people": ", ".join(dict.fromkeys(p.name for step in plan for p in (step[1] | step[2]))),
                        "price": sum(step[0]._for_staff(step[1])[0] for step in plan)}))
            rec.time_ids = commands

    def _times(self, limit=80):
        self.ensure_one()
        wishes = [(s._origin, self._person_for(s._origin)) for s in self.service_ids]
        found = self.env["salon.booking.line"]._find_times(self.branch_id._origin, self.day, wishes, self.gender, 500 if self.start else limit)
        if self.start:
            found = [f for f in found if f[0] >= self.start][:1]
        return found

    def _person_for(self, service):
        """The chosen person does what they can; anyone else does the rest."""
        staff = self.staff_id._origin
        return staff if staff and service.skill_ids <= staff.skill_ids else self.env["salon.staff"]

    def action_later(self):
        return self._again(self.day + timedelta(days=1))

    def action_earlier(self):
        return self._again(max(self.day - timedelta(days=1), self.branch_id._today()))

    def _again(self, day):
        self.write({"day": day, "start": False})
        return self._reopen()

    def _reopen(self):
        return {"type": "ir.actions.act_window", "name": self.env._("New Booking"), "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new"}

    def _get_client(self):
        if self.client_id:
            return self.client_id
        if not self.new_name:
            raise UserError(self.env._("Choose a client or type the name of a new one."))
        self.client_id = self.env["salon.client"].create({"name": self.new_name, "phone": self.new_phone, "gender": self.new_gender,
                                                          "company_id": self.company_id.id, "branch_id": self.branch_id.id})
        return self.client_id

    def action_book_first(self):
        self.ensure_one()
        times = self._times(1)
        if not times:
            raise UserError(self.env._("No free time on this day. Try another day or anyone who can do it."))
        return self._book(times[0][0])

    def _book(self, start):
        self.ensure_one()
        client = self._get_client()
        # Look again: someone else may have taken it since the list was shown.
        plan = next((plan for moment, plan in self.env["salon.booking.line"]._find_times(
            self.branch_id, self.branch_id._local(start).date(), [(s, self._person_for(s)) for s in self.service_ids], self.gender, 500) if moment == start), None)
        if not plan:
            raise UserError(self.env._("This time was just taken. Choose another one."))
        booking = self.env["salon.booking"].create({
            "client_id": client.id, "branch_id": self.branch_id.id, "source": self.source, "note": self.note, "line_ids": [(0, 0, {
                "service_id": service.id, "staff_id": staff.id, "staff2_id": second.id, "room_id": room.id, "start": at,
                "package_line_id": client._package_lines(service)[:1].id}) for service, staff, second, room, at in plan]})
        if self.waiting_id:
            self.waiting_id.state = "booked"
        return {"type": "ir.actions.act_window", "res_model": "salon.booking", "res_id": booking.id, "view_mode": "form", "name": booking.name}

    def action_wait(self):
        self.ensure_one()
        if not self.service_ids:
            raise UserError(self.env._("Choose a service first."))
        waiting = self.env["salon.waiting"].create({
            "client_id": self._get_client().id, "branch_id": self.branch_id.id, "service_ids": [(6, 0, self.service_ids.ids)],
            "staff_id": self.staff_id.id, "date_from": self.day, "date_to": self.day, "note": self.note})
        return {"type": "ir.actions.act_window", "res_model": "salon.waiting", "res_id": waiting.id, "view_mode": "form", "name": self.env._("Waiting List")}


class SalonBookTime(models.TransientModel):
    _name = "salon.book.time"
    _description = "Free Time"
    _order = "start"

    wizard_id = fields.Many2one("salon.book", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="wizard_id.company_id.currency_id")
    start = fields.Datetime(required=True)
    clock = fields.Char(string="Time")
    people = fields.Char(string="With")
    price = fields.Monetary()

    def action_book(self):
        self.ensure_one()
        return self.wizard_id._book(self.start)


class SalonMove(models.TransientModel):
    _name = "salon.move"
    _description = "Move Booking"

    booking_id = fields.Many2one("salon.booking", required=True)
    start = fields.Datetime(string="New Time", required=True)

    def action_move(self):
        self.ensure_one()
        self.booking_id._shift(self.start)


class SalonRepeat(models.TransientModel):
    _name = "salon.repeat"
    _description = "Repeat a Booking"

    booking_id = fields.Many2one("salon.booking", required=True)
    every = fields.Integer(required=True, default=4)
    unit = fields.Selection([("7", "Weeks"), ("1", "Days")], default="7", required=True)
    times = fields.Integer(string="Number of Bookings", required=True, default=3)

    @api.constrains("every", "times")
    def _check_numbers(self):
        for rec in self:
            if rec.every < 1 or not 1 <= rec.times <= 52:
                raise ValidationError(self.env._("Repeat between 1 and 52 times."))

    def action_repeat(self):
        """Book the same people at the same hour. Times that are taken are left out and named."""
        self.ensure_one()
        booking, branch = self.booking_id, self.booking_id.branch_id
        made, missed = self.env["salon.booking"], []
        for i in range(1, self.times + 1):
            days = i * self.every * int(self.unit)

            def later(moment):
                # The same time on the clock, also when summer time starts in between.
                return branch._utc(branch._local(moment) + timedelta(days=days))

            try:
                with self.env.cr.savepoint():
                    made |= self.env["salon.booking"].create({
                        "client_id": booking.client_id.id, "branch_id": branch.id, "source": "repeat", "people": booking.people, "note": booking.note,
                        "line_ids": [(0, 0, {
                            "service_id": l.service_id.id, "staff_id": l.staff_id.id, "staff2_id": l.staff2_id.id, "person_id": l.person_id.id,
                            "guest": l.guest, "start": later(l.start), "minutes": l.minutes}) for l in booking.line_ids]})
            except (ValidationError, UserError) as err:
                missed.append("%s: %s" % (branch._local(later(booking.start)).strftime("%Y-%m-%d %H:%M"), err.args[0]))
        if missed:
            booking.message_post(body=self.env._("Not repeated: %s", "; ".join(missed)))
        if not made:
            raise UserError(self.env._("None of the times is free. %s", "; ".join(missed)))
        action = {"type": "ir.actions.act_window", "name": self.env._("Repeated Bookings"), "res_model": "salon.booking", "view_mode": "list,form",
                  "domain": [("id", "in", made.ids)]}
        if not missed:
            return action
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "warning", "sticky": True, "title": self.env._("%s booked, some times were not free", len(made)), "message": "; ".join(missed), "next": action}}
