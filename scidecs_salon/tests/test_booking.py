# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import SalonCommon


@tagged("post_install", "-at_install")
class TestBooking(SalonCommon):

    def test_no_double_booking(self):
        self.book((self.cut, self.asha, 10))
        with self.assertRaises(ValidationError):
            self.book((self.cut, self.asha, 10.5), client=self.other)
        self.book((self.cut, self.asha, 11), client=self.other)
        self.book((self.cut, self.ravi, 10.5), client=self.other)

    def test_cancelled_time_is_free_again(self):
        booking = self.book((self.cut, self.asha, 10))
        booking.action_cancel()
        self.book((self.cut, self.asha, 10), client=self.other)
        with self.assertRaises(ValidationError):
            booking.action_reopen()

    def test_haircut_while_colour_sets(self):
        self.book((self.colour, self.asha, 10))  # busy 10:00-10:30 and 11:30-12:00
        self.book((self.cut, self.asha, 10.5), client=self.other)
        with self.assertRaises(ValidationError):
            self.book((self.cut, self.asha, 11), client=self.other)

    def test_room_and_cleaning_time(self):
        nina = self._staff("Nina", self.massage_skill)
        first = self.book((self.massage, self.tara, 10))
        self.assertEqual(first.line_ids.room_id, self.room)
        second = self.book((self.massage, nina, 10.5), client=self.other)
        self.assertFalse(second.line_ids.room_id)
        with self.assertRaises(ValidationError):
            second.line_ids.room_id = self.room
        with self.assertRaises(ValidationError):  # 15 minutes of cleaning
            self.book((self.massage, self.tara, 11), client=self.other)
        self.book((self.massage, self.tara, 11.25), client=self.other)

    def test_couple_room_holds_two(self):
        couple = self.env["salon.room"].create({"name": "Couple", "kind": "couple", "places": 2, "branch_id": self.branch.id})
        nina, omar = self._staff("Nina", self.massage_skill), self._staff("Omar", self.massage_skill)
        line = lambda staff: {"service_id": self.massage.id, "staff_id": staff.id, "start": self.at(10), "room_id": couple.id}
        self.book(line(self.tara), line(nina), people=2)
        with self.assertRaises(ValidationError):
            self.book(line(omar), client=self.other)

    def test_two_people_needed(self):
        four_hands = self._service("Four Hands", self.spa, 5000, 60, self.massage_skill, staff_needed="2")
        found = self.env["salon.booking.line"]._find_times(self.branch, self.tomorrow, [(four_hands, self.env["salon.staff"])])
        self.assertFalse(found)
        nina = self._staff("Nina", self.massage_skill)
        moment, plan = self.env["salon.booking.line"]._find_times(self.branch, self.tomorrow, [(four_hands, self.env["salon.staff"])])[0]
        self.assertEqual(plan[0][1] | plan[0][2], self.tara | nina)
        self.book({"service_id": four_hands.id, "staff_id": self.tara.id, "staff2_id": nina.id, "start": moment})
        with self.assertRaises(ValidationError):
            self.book({"service_id": self.massage.id, "staff_id": nina.id, "start": moment}, client=self.other)

    def test_skills_hours_and_time_off(self):
        with self.assertRaises(ValidationError):
            self.book((self.colour, self.ravi, 10))
        with self.assertRaises(ValidationError):
            self.book((self.cut, self.ravi, 19.5))
        self.book((self.cut, self.ravi, 19.5), allow_exception=True)
        self.env["salon.time.off"].create({"staff_id": self.asha.id, "date_from": self.at(13), "date_to": self.at(15)})
        with self.assertRaises(ValidationError):
            self.book((self.cut, self.asha, 14))
        self.book((self.cut, self.asha, 12))

    def test_split_shift(self):
        day = str(self.tomorrow.weekday())
        self.ravi.shift_ids = [(0, 0, {"weekday": day, "hour_from": 9, "hour_to": 12}), (0, 0, {"weekday": day, "hour_from": 16, "hour_to": 20})]
        with self.assertRaises(ValidationError):
            self.book((self.cut, self.ravi, 11.5))
        self.book((self.cut, self.ravi, 16))
        with self.assertRaises(ValidationError):
            self.ravi.shift_ids = [(0, 0, {"weekday": day, "hour_from": 11, "hour_to": 13})]

    def test_find_times(self):
        Line = self.env["salon.booking.line"]
        self.book((self.cut, self.asha, 9), (self.cut, self.ravi, 9))
        found = Line._find_times(self.branch, self.tomorrow, [(self.cut, self.env["salon.staff"])])
        self.assertEqual(found[0][0], self.at(10))
        found = Line._find_times(self.branch, self.tomorrow, [(self.cut, self.env["salon.staff"])], gender="male")
        self.assertTrue(all(plan[0][1] == self.ravi for _m, plan in found))
        moment, plan = Line._find_times(self.branch, self.tomorrow, [(self.cut, self.asha), (self.massage, self.env["salon.staff"])])[0]
        self.assertEqual((plan[1][1], plan[1][3], plan[1][4]), (self.tara, self.room, moment + timedelta(hours=1)))

    def test_every_offered_time_can_be_booked(self):
        """The search and the check must agree, also around a colour's setting time."""
        self.book((self.colour, self.asha, 10), (self.cut, self.ravi, 13))
        self.env["salon.time.off"].create({"staff_id": self.asha.id, "date_from": self.at(15), "date_to": self.at(16)})
        self.branch.slot_minutes = "30"
        for wishes in ([(self.cut, self.asha)], [(self.colour, self.asha)], [(self.cut, self.env["salon.staff"]), (self.massage, self.tara)]):
            found = self.env["salon.booking.line"]._find_times(self.branch, self.tomorrow, wishes, limit=100)
            self.assertTrue(found)
            for _moment, plan in found:
                booking = self.book(*[{"service_id": s.id, "staff_id": p.id, "room_id": r.id, "start": at} for s, p, _second, r, at in plan], client=self.other)
                booking.sudo().state = "cancelled"

    def test_grade_price_and_time(self):
        self.cut.grade_ids = [(0, 0, {"grade_id": self.senior.id, "price": 1500, "minutes": 75})]
        self.asha.grade_id = self.senior
        line = self.book((self.cut, self.asha, 10)).line_ids
        self.assertEqual((line.price, line.minutes), (1500, 75))
        line.staff_id = self.ravi
        self.assertEqual((line.price, line.minutes), (1000, 60))
        line = self.book({"service_id": self.cut.id, "staff_id": self.asha.id, "start": self.at(14), "price": 900}).line_ids
        self.assertEqual((line.price, line.minutes), (900, 75))

    def test_visit_takes_materials(self):
        before = self.stock(self.tube)
        booking = self.book((self.colour, self.asha, 10))
        booking.action_arrived()
        booking.action_start()
        material = booking.material_ids
        self.assertEqual(material.planned, 2)
        material.quantity = 3
        booking.line_ids.formula = "6.3 with 20 vol"
        booking.action_finish()
        self.assertEqual(self.stock(self.tube), before - 3)
        self.assertEqual((booking.line_ids.material_cost, material.difference), (300, 1))
        self.assertEqual(self.client.formula_ids.formula, "6.3 with 20 vol")
        self.assertEqual(self.client.visit_count, 1)
        with self.assertRaises(UserError):
            material.quantity = 1
        with self.assertRaises(UserError):
            booking.with_user(self.desk).line_ids.start = self.at(12)

    def test_patch_test(self):
        self.colour.patch_days = 90
        booking = self.book((self.colour, self.asha, 10))
        self.assertIn("patch test", booking.warning)
        with self.assertRaises(UserError):
            booking.action_start()
        test = self.env["salon.patch.test"].create({"client_id": self.client.id, "date": self.tomorrow - timedelta(days=100)})
        with self.assertRaises(UserError):
            booking.action_start()
        test.date = self.tomorrow - timedelta(days=5)
        booking.action_start()

    def test_exception_is_for_managers(self):
        self.colour.patch_days = 90
        booking = self.book((self.colour, self.asha, 10))
        with self.assertRaises(AccessError):
            booking.with_user(self.desk).allow_exception = True
        booking.with_user(self.boss).allow_exception = True
        booking.action_start()

    def test_no_show_fee(self):
        self.branch.write({"fee_percent": 50, "fee_tax_ids": [(6, 0, self.tax18.ids)]})
        booking = self.book((self.cut, self.asha, 10))
        with self.assertRaises(UserError):
            booking.action_charge_fee()
        booking.action_no_show()
        booking.with_user(self.desk).action_charge_fee()
        self.assertEqual(booking.bill_ids.amount_total, 590)
        self.assertEqual(self.client.no_show_count, 1)
        self.pay(booking.bill_ids)

    def test_late_cancellation(self):
        self.branch.write({"cancel_hours": 48, "fee_percent": 20})
        booking = self.book((self.cut, self.asha, 10))
        booking.action_cancel()
        self.assertTrue(booking.late_cancel)
        self.branch.cancel_hours = 1
        early = self.book((self.cut, self.asha, 19))
        early.action_cancel()
        self.assertFalse(early.late_cancel)

    def test_waiting_list(self):
        booking = self.book((self.cut, self.asha, 10))
        waiting = self.env["salon.waiting"].create({"client_id": self.other.id, "branch_id": self.branch.id, "service_ids": [(6, 0, self.cut.ids)],
                                                    "date_from": self.tomorrow, "date_to": self.tomorrow})
        action = booking.action_cancel()
        self.assertEqual(self.env[action["res_model"]].search(action["domain"]), waiting)
        wizard = self.env["salon.book"].with_context(waiting.action_book()["context"]).create({})
        wizard.action_book_first()
        self.assertEqual(waiting.state, "booked")

    def test_move_whole_visit(self):
        booking = self.book((self.cut, self.asha, 10), (self.cut, self.ravi, 11))
        booking._shift(self.at(10.5))
        self.assertEqual(booking.line_ids.sorted("start").mapped("start"), [self.at(10.5), self.at(11.5)])
        self.book((self.cut, self.ravi, 14), client=self.other)
        with self.assertRaises(ValidationError):
            booking._shift(self.at(13))

    def test_repeat(self):
        booking = self.book((self.cut, self.asha, 10))
        self.book({"service_id": self.cut.id, "staff_id": self.asha.id, "start": self.at(10, self.tomorrow + timedelta(days=14))}, client=self.other)
        self.env["salon.repeat"].create({"booking_id": booking.id, "every": 1, "unit": "7", "times": 3}).action_repeat()
        self.assertEqual(self.env["salon.booking"].search_count([("client_id", "=", self.client.id)]), 3)

    def test_wizard_books_new_client(self):
        wizard = self.env(user=self.desk)["salon.book"].create({"branch_id": self.branch.id, "new_name": "Walk In", "new_phone": "+91 90000 55555",
                                                                "service_ids": [(6, 0, (self.cut | self.massage).ids)], "day": self.tomorrow})
        self.assertTrue(wizard.time_ids)
        self.assertEqual(wizard.time_ids[0].price, 4000)
        booking = self.env["salon.booking"].browse(wizard.time_ids[0].action_book()["res_id"])
        self.assertEqual((booking.client_id.name, len(booking.line_ids)), ("Walk In", 2))
        self.assertTrue(booking.client_id.partner_id)

    def test_board(self):
        self.book((self.colour, self.asha, 10))
        self.book((self.cut, self.asha, 10.5), client=self.other)
        data = self.env["salon.board"].get_data(str(self.tomorrow), self.branch.id)
        column = next(c for c in data["columns"] if c["id"] == self.asha.id)
        self.assertEqual([(i["from"], i["lane"], i["lanes"]) for i in column["items"]], [(600, 0, 2), (630, 1, 2)])
        self.assertEqual(self.branch.board_time(str(self.tomorrow), 600), str(self.at(10)))
        self.assertFalse(self.branch.board_time(str(self.tomorrow - timedelta(days=3)), 600))

    def test_reminder(self):
        self.branch.remind_email = True
        self.client.write({"email": "one@example.com", "marketing_ok": True})
        booking = self.book((self.cut, self.asha, 10))
        quiet = self.book((self.cut, self.ravi, 10), client=self.other)
        self.env["salon.booking"]._cron_remind()
        self.assertTrue(booking.reminded and quiet.reminded)
        mail = self.env["mail.mail"].search([("model", "=", "salon.booking"), ("res_id", "in", (booking | quiet).ids)])
        self.assertEqual(mail.res_id, booking.id)
        self.assertIn("one@example.com", mail.email_to)
        self.assertIn("Asha", mail.body_html)
