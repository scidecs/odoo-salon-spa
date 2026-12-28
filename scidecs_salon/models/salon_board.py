# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models

from . import compat
from .salon_booking import TAKES_TIME


class SalonBoard(models.AbstractModel):
    """Data for the day board, the first screen of the app."""
    _name = "salon.board"
    _description = "Day Board"

    @api.model
    def get_data(self, day=False, branch_id=False):
        Line = self.env["salon.booking.line"]
        compat.check_access(Line, "read")
        reception = self.env.user.has_group("scidecs_salon.group_salon_reception")
        manager = self.env.user.has_group("scidecs_salon.group_salon_manager")
        branches = self.env["salon.branch"].search([("company_id", "=", self.env.company.id)])
        branch = branches.filtered(lambda b: b.id == branch_id) or branches[:1]
        if not branch:
            return {"empty": True, "manager": manager}
        day = fields.Date.to_date(day) or branch._today()
        start, end = branch._day_bounds(day)
        lines = Line.search([("branch_id", "=", branch.id), ("state", "in", TAKES_TIME + ("no_show",)), ("start", "<", end), ("end", ">", start)])
        team = self.env["salon.staff"].search([("branch_ids", "in", branch.ids), ("bookable", "=", True)])
        if not reception:
            team = team.filtered(lambda s: s.user_id == self.env.user)

        def minute(moment):
            """Minutes after midnight on the branch's clock."""
            return int((branch._local(moment) - fields.Datetime.to_datetime(day)).total_seconds() // 60)

        columns, opens, closes = [], [branch.open_from * 60], [branch.open_to * 60]
        for person in team:
            work = [(minute(a), minute(b)) for a, b in person._windows(branch, day)]
            opens += [a for a, _b in work]
            closes += [b for _a, b in work]
            mine = lines.filtered(lambda l: person in (l.staff_id | l.staff2_id))
            columns.append({"id": person.id, "name": person.name, "role": dict(person._fields["role"]._description_selection(self.env))[person.role],
                            "image": bool(person.image_128), "color": person.color, "work": work, "items": self._lanes([self._item(l, minute) for l in mine])})
        loose = lines.filtered(lambda l: not l.staff_id)
        if loose:
            columns.append({"id": 0, "name": self.env._("Nobody yet"), "role": "", "image": False, "color": 0, "work": [], "items": self._lanes([self._item(l, minute) for l in loose])})
        opens += [minute(l.start) for l in lines]
        closes += [minute(l.busy_to) for l in lines]
        now = self.env["salon.branch"]._now()
        bookings = lines.booking_id
        return {
            "empty": False, "manager": manager, "reception": reception, "day": fields.Date.to_string(day), "today": fields.Date.to_string(branch._today()),
            "title": day.strftime("%A, %d %B %Y"), "branch_id": branch.id, "branches": [{"id": b.id, "name": b.name} for b in branches],
            "from": max(int(min(opens) // 60), 0), "to": min(-int(-max(closes) // 60), 24), "now": minute(now) if start <= now < end else -1,
            "step": int(branch.slot_minutes), "columns": columns, "has_services": bool(self.env["salon.service"].search_count([], limit=1)),
            "stats": {
                "booked": len(bookings.filtered(lambda b: b.state == "confirmed")), "here": len(bookings.filtered(lambda b: b.state in ("arrived", "in_service"))),
                "done": len(bookings.filtered(lambda b: b.state == "done")),
                "waiting": self.env["salon.waiting"].search_count([("state", "=", "waiting"), ("branch_id", "=", branch.id), ("date_from", "<=", day), ("date_to", ">=", day)]) if reception else 0},
        }

    @api.model
    def _item(self, line, minute):
        return {
            "id": line.id, "booking_id": line.booking_id.id, "from": minute(line.start), "to": minute(line.end), "free": minute(line.busy_to),
            "set_from": minute(line.set_from) if line.set_from else 0, "set_to": minute(line.set_to) if line.set_to else 0, "clock": line._clock(),
            "client": line.guest or line.client_id.name, "service": line.service_id.name, "room": line.room_id.name or "", "state": line.state,
            "alert": bool(line.client_id.allergies or line.client_id.health_notes), "package": bool(line.package_line_id), "lane": 0, "lanes": 1}

    @api.model
    def _lanes(self, items):
        """Side by side where a short service sits inside the setting time of a longer one."""
        items.sort(key=lambda i: (i["from"], -i["to"]))
        group, until = [], -1
        for item in items:
            if item["from"] >= until:
                group, until = [], -1
            taken = {i["lane"] for i in group if i["free"] > item["from"]}
            item["lane"] = next(n for n in range(len(items) + 1) if n not in taken)
            group.append(item)
            until = max(until, item["free"])
            wide = max(i["lane"] for i in group) + 1
            for i in group:
                i["lanes"] = wide
        return items

    @api.model
    def open_list(self, kind, day, branch_id):
        branch = self.env["salon.branch"].browse(branch_id)
        day = fields.Date.to_date(day)
        start, end = branch._day_bounds(day)
        if kind == "waiting":
            return {"type": "ir.actions.act_window", "name": self.env._("Waiting List"), "res_model": "salon.waiting", "views": [[False, "list"], [False, "form"]],
                    "domain": [("state", "=", "waiting"), ("branch_id", "=", branch.id), ("date_from", "<=", day), ("date_to", ">=", day)]}
        states = {"booked": ("confirmed",), "here": ("arrived", "in_service"), "done": ("done",)}[kind]
        return {"type": "ir.actions.act_window", "name": self.env._("Bookings"), "res_model": "salon.booking", "views": [[False, "list"], [False, "form"]],
                "domain": [("branch_id", "=", branch.id), ("state", "in", states), ("start", "<", end), ("end", ">", start)]}

    @api.model
    def load_starter(self):
        """A short list of common services, so a new salon has something to book. Prices are for the owner to set."""
        self.env["salon.service"].check_access_rights("create") if compat.ODOO_MAJOR < 18 else self.env["salon.service"].check_access("create")
        if self.env["salon.service"].with_context(active_test=False).search_count([("company_id", "=", self.env.company.id)], limit=1):
            return False
        plan = [
            (self.env._("Hair"), "hair", [(self.env._("Haircut and Styling"), 45, 0, 0, 42, "chair"), (self.env._("Beard Trim"), 20, 0, 0, 21, "chair"), (self.env._("Blow Dry"), 30, 0, 0, 0, "chair"),
                                 (self.env._("Hair Spa"), 60, 0, 0, 30, "chair"), (self.env._("Root Colour"), 90, 30, 35, 35, "chair"), (self.env._("Full Colour"), 120, 45, 40, 60, "chair")]),
            (self.env._("Skin and Beauty"), "beauty", [(self.env._("Clean-up"), 30, 0, 0, 30, False), (self.env._("Facial"), 60, 0, 0, 30, False), (self.env._("Waxing, Full Arms"), 30, 0, 0, 28, False), (self.env._("Threading"), 15, 0, 0, 21, False)]),
            (self.env._("Nails"), "nails", [(self.env._("Manicure"), 45, 0, 0, 28, "nails"), (self.env._("Pedicure"), 60, 0, 0, 28, "nails")]),
            (self.env._("Spa and Massage"), "spa", [(self.env._("Swedish Massage"), 60, 0, 0, 0, "room"), (self.env._("Deep Tissue Massage"), 60, 0, 0, 0, "room"), (self.env._("Head, Neck and Shoulders"), 30, 0, 0, 0, "room")])]
        for i, (name, kind, services) in enumerate(plan):
            category = self.env["salon.service.category"].create({"name": name, "kind": kind, "sequence": (i + 1) * 10, "color": i + 1})
            for j, (label, minutes, after, setting, repeat, room) in enumerate(services):
                self.env["salon.service"].create({
                    "name": label, "category_id": category.id, "minutes": minutes, "set_after": after, "set_minutes": setting, "repeat_days": repeat, "room_kind": room,
                    "clean_minutes": 10 if kind == "spa" else 0, "price": 0.0, "sequence": j * 10})
        return True


class SalonBranch(models.Model):
    _inherit = "salon.branch"

    def board_time(self, day, minute):
        """UTC moment of a click on the day board, or False when it has passed."""
        self.ensure_one()
        moment = self._at(fields.Date.to_date(day), int(minute) / 60.0)
        return False if moment < self._now() - timedelta(minutes=int(self.slot_minutes)) else fields.Datetime.to_string(moment)
