# -*- coding: utf-8 -*-
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import SalonCommon


@tagged("post_install", "-at_install")
class TestPay(SalonCommon):

    def plan(self, staff=None, rules=(), **vals):
        plan = self.env["salon.pay.plan"].create(dict({"name": "Plan", "company_id": self.company.id, "rule_ids": [(0, 0, r) for r in rules]}, **vals))
        (staff or self.asha).plan_id = plan
        return plan

    def earned(self, bill, staff=None):
        return sum(bill.commission_ids.filtered(lambda c: not staff or c.staff_id == staff).mapped("amount"))

    def statement(self, staff=None, calculate=True, **vals):
        today = self.branch._today()
        record = self.env["salon.pay.statement"].create(dict({"staff_id": (staff or self.asha).id, "date_from": today + relativedelta(day=1), "date_to": today + relativedelta(day=31)}, **vals))
        if calculate:
            record.action_calculate()
        return record

    def test_most_exact_rule_wins(self):
        self.plan(rules=[{"applies": "services", "value": 10}, {"applies": "category", "category_ids": [(6, 0, self.hair.ids)], "value": 20},
                         {"applies": "service", "service_ids": [(6, 0, self.cut.ids)], "pay": "fixed", "value": 150}, {"applies": "products", "value": 5}])
        self.assertEqual(self.earned(self.bill((self.cut, self.asha), finish=True)), 150)
        self.assertEqual(self.earned(self.bill((self.colour, self.asha), finish=True)), 400)
        self.assertEqual(self.earned(self.bill((self.shampoo, self.asha), finish=True)), 25)

    def test_salary_only_earns_no_commission(self):
        self.plan(terms="salary", rules=[{"applies": "services", "value": 10}])
        bill = self.bill((self.cut, self.asha), finish=True)
        self.assertEqual((self.earned(bill), bill.commission_ids.sales), (0, 1000))

    def test_share_after_materials(self):
        self.plan(terms="share", share=50, after_materials=True)
        booking = self.book((self.colour, self.asha, 10))
        bill = self.env["salon.bill"].browse(booking.action_bill()["res_id"])
        self.pay(bill)
        self.assertEqual(self.earned(bill), 900)  # half of 2000 - 2 tubes at 100

    def test_two_people_and_upsell(self):
        self.plan(rules=[{"applies": "services", "value": 10}], upsell_percent=5)
        self.plan(self.ravi, rules=[{"applies": "services", "value": 20}])
        bill = self.bill({"kind": "service", "service_id": self.cut.id, "staff_id": self.ravi.id, "staff2_id": self.asha.id, "first_share": 60, "upsell": True, "sold_by_id": self.asha.id}, finish=True)
        self.assertEqual((self.earned(bill, self.ravi), self.earned(bill, self.asha)), (120, 90))

    def test_tip_goes_to_the_person(self):
        self.plan(tip_percent=90)
        bill = self.bill((self.cut, self.asha), {"kind": "tip", "price_unit": 100, "staff_id": self.asha.id}, finish=True)
        self.assertEqual(bill.amount_total, 1280)
        self.assertEqual(self.earned(bill), 90)

    def test_topup_commission(self):
        self.plan(rules=[{"applies": "topup", "value": 2}])
        self.topup(5000, staff_id=self.asha.id)
        self.assertEqual(self.env["salon.commission"].search([("staff_id", "=", self.asha.id)]).amount, 100)

    def test_steps(self):
        plan = self.plan(rules=[{"applies": "services", "value": 10}], slab_ids=[(0, 0, {"amount": 1000, "rate": 15}), (0, 0, {"amount": 3000, "rate": 20})])
        self.assertEqual([plan._slab_extra(b, b * 0.1) for b in (999, 1000, 4000)], [0, 50, 400])
        plan.slab_mode = "above"
        self.assertEqual([plan._slab_extra(b, b * 0.1) for b in (999, 2000, 4000)], [0, 150, 500])

    def test_statement_to_payment(self):
        self.asha.salary = 10000
        self.plan(rules=[{"applies": "services", "value": 10}], slab_ids=[(0, 0, {"amount": 2500, "rate": 20})])
        self.env["salon.target"].create({"staff_id": self.asha.id, "goal": 2000, "step_ids": [(0, 0, {"percent": 100, "reward": 700}), (0, 0, {"percent": 200, "reward": 9000})]})
        self.bill((self.cut, self.asha), (self.colour, self.asha), finish=True)
        self.env["salon.staff.payment"].create({"staff_id": self.asha.id, "amount": 2000, "journal_id": self.cash.id}).action_pay()
        record = self.statement()
        self.assertEqual({l.kind: l.amount for l in record.line_ids}, {"salary": 10000, "commission": 300, "slab": 300, "target": 700})
        self.assertEqual((record.earned, record.advances, record.to_pay), (11300, 2000, 9300))
        record.line_ids = [(0, 0, {"name": "Broken mirror", "amount": -300})]
        record.action_calculate()
        self.assertEqual(record.to_pay, 9000)
        record.action_confirm()
        with self.assertRaises(UserError):
            record.line_ids[0].amount = 5
        record._pay(self.cash)
        self.assertEqual(record.state, "paid")
        lines = self.env["account.move.line"].search([("partner_id", "=", self.asha.partner_id.id), ("account_id.account_type", "=", "liability_payable"), ("parent_state", "=", "posted")])
        self.assertEqual((sum(lines.mapped("balance")), all(lines.mapped("reconciled"))), (0, True))
        with self.assertRaises(ValidationError):
            self.statement(calculate=False)

    def test_minimum_and_part_month(self):
        self.asha.write({"salary": 3000, "date_joined": self.branch._today() + relativedelta(day=1)})
        self.plan(minimum=5000)
        self.assertEqual(self.statement().earned, 5000)
        self.ravi.write({"salary": 31000, "date_joined": "2027-01-17"})
        self.plan(self.ravi)
        record = self.statement(self.ravi, date_from="2027-01-01", date_to="2027-01-31")
        self.assertEqual(record.earned, 15000)

    def test_chair_rent(self):
        self.plan(terms="rent", share=100, rent=1500)
        self.bill((self.cut, self.asha), finish=True)
        record = self.statement()
        self.assertEqual(record.earned, -500)
        record.action_confirm()  # the person owes the salon
        self.assertEqual(sum(record.move_id.line_ids.filtered(lambda l: l.account_id.account_type == "liability_payable").mapped("balance")), 500)

    def test_back_to_draft(self):
        self.asha.salary = 1000
        self.plan()
        record = self.statement()
        record.action_confirm()
        move = record.move_id
        record.action_draft()
        self.assertEqual((record.state, move.state), ("draft", "cancel"))

    def test_paid_commission_is_taken_back_later(self):
        self.plan(terms="commission", rules=[{"applies": "services", "value": 10}])
        bill = self.bill((self.cut, self.asha), finish=True)
        record = self.statement()
        record.action_confirm()
        bill.commission_ids._take_back()
        self.assertEqual(sum(self.env["salon.commission"].search([("staff_id", "=", self.asha.id)]).mapped("amount")), 0)
        following = self.statement(date_from=record.date_to + timedelta(days=1), date_to=record.date_to + timedelta(days=28))
        self.assertEqual(following.earned, -100)

    def test_targets(self):
        Target = self.env["salon.target"]
        base = {"staff_id": self.asha.id, "goal": 1000}
        service, team, clients = Target.create([dict(base, measure="service"), dict(base, measure="team"), dict(base, measure="clients", goal=2)])
        self.bill((self.cut, self.asha), (self.shampoo, self.ravi), finish=True)
        self.bill((self.cut, self.ravi), client=self.other, finish=True)
        self.env.invalidate_all()
        self.assertEqual((service.reached, team.reached, clients.reached), (1000, 2500, 1))
        action = service.action_next_month()
        self.assertEqual(len(Target.search(action["domain"])), 1)
