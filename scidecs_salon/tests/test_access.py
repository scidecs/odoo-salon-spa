# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import SalonCommon


@tagged("post_install", "-at_install")
class TestAccess(SalonCommon):

    def test_stylist_sees_own_work(self):
        mine = self.book((self.cut, self.asha, 10))
        theirs = self.book((self.cut, self.ravi, 10), client=self.other)
        env = self.env(user=self.stylist)
        self.assertEqual(env["salon.booking"].search([]), mine)
        self.assertEqual(env["salon.booking.line"].search([]), mine.line_ids)
        self.assertEqual(env["salon.client"].search([]), self.client)
        with self.assertRaises(AccessError):
            theirs.with_user(self.stylist).read(["note"])
        for model in ("salon.bill", "salon.credit", "salon.pay.plan"):
            with self.assertRaises(AccessError):
                env[model].search([])
        with self.assertRaises(AccessError):
            self.ravi.with_user(self.stylist).read(["salary"])

    def test_stylist_does_the_visit(self):
        booking = self.book((self.colour, self.asha, 10), (self.massage, self.tara, 12))
        own = booking.with_user(self.stylist)
        own.action_arrived()
        own.action_start()
        line = self.env(user=self.stylist)["salon.booking.line"].search([("booking_id", "=", booking.id)])
        self.assertEqual(line.staff_id, self.asha)
        own.material_ids.quantity = 1
        line.formula = "7.1"
        with self.assertRaises(AccessError):
            line.price = 1
        own.action_finish()
        self.assertTrue(all(booking.line_ids.mapped("materials_taken")))
        with self.assertRaises(AccessError):
            own.action_bill()

    def test_stylist_sees_own_pay(self):
        self.bill((self.cut, self.asha), (self.cut, self.ravi), finish=True)
        env = self.env(user=self.stylist)
        self.assertEqual(env["salon.commission"].search([]).staff_id, self.asha)
        self.asha.plan_id = self.env["salon.pay.plan"].create({"name": "P"})
        self.asha.salary = 1000
        record = self.env["salon.pay.statement"].create({"staff_id": self.asha.id})
        record.action_calculate()
        self.assertFalse(env["salon.pay.statement"].search([]))
        record.action_confirm()
        env.invalidate_all()
        self.assertEqual(env["salon.pay.statement"].search([]).line_ids.amount, 1000)
        with self.assertRaises(AccessError):
            env["salon.pay.statement"].search([]).line_ids.amount = 5000

    def test_reception_cannot_touch_prices_or_pay(self):
        env = self.env(user=self.desk)
        for model, vals in (("salon.offer", {"name": "Free", "value": 100}), ("salon.pay.statement", {"staff_id": self.asha.id}), ("salon.package", {"name": "P", "price": 1})):
            with self.assertRaises(AccessError):
                env[model].create(vals)
        with self.assertRaises(AccessError):
            self.cut.with_user(self.desk).price = 1
        with self.assertRaises(AccessError):
            self.asha.with_user(self.desk).read(["salary"])
        with self.assertRaises(AccessError):
            env["salon.credit"].create({"name": "Free", "client_id": self.client.id, "kind": "bonus", "reason": "goodwill", "date": "2027-01-01", "amount": 999})
        with self.assertRaises(AccessError):
            env["salon.pay.plan"].search([])

    def test_fields_the_app_sets(self):
        booking = self.book((self.cut, self.asha, 10), user=self.desk)
        with self.assertRaises(AccessError):
            booking.state = "done"
        bill = self.bill((self.cut, self.asha), user=self.desk, state="done")
        self.assertEqual(bill.state, "draft")
        with self.assertRaises(AccessError):
            bill.line_ids.net_unit = 1
        with self.assertRaises(AccessError):
            self.bill({"kind": "fee", "product_id": self.env.ref("scidecs_salon.product_fee").id, "price_unit": 1}, user=self.desk)
        with self.assertRaises(AccessError):
            bill.with_user(self.stylist).action_finish()

    def test_companies_are_separate(self):
        other = self.env["res.company"].create({"name": "Second Salon"})
        branch = self.env["salon.branch"]._get(other)
        client = self.env["salon.client"].create({"name": "Elsewhere", "company_id": other.id, "branch_id": branch.id})
        self.assertNotIn(client, self.env(user=self.boss)["salon.client"].search([]))
        with self.assertRaises(UserError):
            self.book((self.cut, self.asha, 10), client=client)
