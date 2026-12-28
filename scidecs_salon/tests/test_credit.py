# -*- coding: utf-8 -*-
from datetime import datetime, time, timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models import compat
from .common import SalonCommon


@tagged("post_install", "-at_install")
class TestCredit(SalonCommon):

    def test_topup_with_extra(self):
        plan = self.env["salon.topup.plan"].create({"name": "Gold", "pay": 5000, "bonus": 1000, "bonus_days": 30})
        wizard = self.env(user=self.desk)["salon.topup"].create({"client_id": self.client.id, "plan_id": plan.id, "journal_id": self.cash.id})
        self.assertEqual(wizard.amount, 5000)
        wizard.action_topup()
        self.assertEqual((self.client.credit_paid, self.client.credit_bonus), (5000, 1000))
        self.assertEqual(self.receivable(self.client), -5000)  # an advance in accounting, only for the money received
        with self.later(31):
            self.assertEqual((self.client.credit_paid, self.client.credit_bonus), (5000, 0))

    def test_day_is_the_salons_day(self):
        """20:00 UTC is already the next day in India, also for users and scheduled actions without a time zone."""
        self.desk.tz = False
        client = self.client.with_user(self.desk).with_context(tz=False)
        late = datetime.combine(self.branch._today() + timedelta(days=5), time(20))
        with patch.object(type(self.branch), "_now", lambda branch: late):
            self.assertEqual(compat.today(client), late.date() + timedelta(days=1))

    def test_credit_pays_part_of_a_bill(self):
        self.topup(5000)
        bill = self.bill((self.cut, self.asha))
        bill.action_use_credit()
        self.assertEqual((bill.paid_use, bill.balance), (1180, 0))
        self.pay(bill)
        self.env.invalidate_all()
        self.assertEqual((self.client.credit_paid, self.receivable(self.client)), (3820, -3820))

    def test_part_credit_part_cash(self):
        self.topup(1000)
        self.topup(1000)
        bill = self.bill((self.colour, self.asha))  # 2360
        bill.paid_use = 1500
        self.assertEqual(bill.balance, 860)
        self.pay(bill)
        self.env.invalidate_all()
        self.assertEqual((self.client.credit_paid, self.receivable(self.client)), (500, -500))

    def test_credit_with_money_still_owed(self):
        self.topup(1000)
        bill = self.bill((self.colour, self.asha))
        bill.paid_use = 400
        bill.action_finish()
        self.check_invoice(bill)
        self.assertEqual(bill.balance, 1960)
        self.env.invalidate_all()
        self.assertEqual(self.client.credit_paid, 600)

    def test_bonus_lowers_the_bill(self):
        self.env["salon.credit"]._give_bonus(self.client, 590, "goodwill", "Sorry", 30)
        bill = self.bill((self.cut, self.asha))
        bill.action_use_credit()
        self.assertAlmostEqual(bill.amount_total, 590, delta=0.02)
        self.pay(bill)
        self.env.invalidate_all()
        self.assertLess(self.client.credit_bonus, 0.03)

    def test_not_more_than_there_is(self):
        self.topup(100)
        bill = self.bill((self.cut, self.asha))
        bill.paid_use = 500
        with self.assertRaises(UserError):
            bill.action_finish()

    def test_family_shares_credit(self):
        family = self.env["salon.family"].create({"name": "Family", "payer_id": self.client.id})
        self.other.family_id = family
        self.topup(2000)
        self.assertEqual(self.other.credit_paid, 2000)
        bill = self.bill((self.cut, self.asha), client=self.other)
        bill.action_use_credit()
        self.pay(bill)
        self.env.invalidate_all()
        self.assertEqual((self.client.credit_paid, self.receivable(self.client), self.receivable(self.other)), (820, -820, 0))

    def test_family_credit_and_own_cash(self):
        """The bill moves to the payer when their credit is used, together with what the member paid."""
        self.other.family_id = self.env["salon.family"].create({"name": "Family", "payer_id": self.client.id})
        self.topup(500)
        bill = self.bill((self.cut, self.asha), client=self.other)
        bill.paid_use = 500
        self.pay(bill)
        self.assertEqual((self.receivable(self.client), self.receivable(self.other)), (0, 0))

    def test_refund(self):
        self.topup(1000)
        self.env["salon.credit"]._give_bonus(self.client, 300, "goodwill", "Sorry")
        with self.assertRaises(UserError):
            self.env["salon.credit"]._refund(self.client, 1200, self.cash)
        change = {"client_id": self.client.id, "what": "refund", "amount": 400, "journal_id": self.cash.id}
        with self.assertRaises(AccessError):
            self.env(user=self.desk)["salon.credit.change"].create(change)
        self.env(user=self.boss)["salon.credit.change"].create(change).action_apply()
        self.env.invalidate_all()
        self.assertEqual((self.client.credit_paid, self.client.credit_bonus, self.receivable(self.client)), (600, 300, -600))
        bill = self.bill((self.cut, self.asha))
        bill.paid_use = 600
        self.pay(bill)
        self.assertEqual(self.receivable(self.client), 0)

    def test_transfer(self):
        self.topup(1000)
        self.env["salon.credit"]._transfer(self.client, self.other, 400)
        self.env.invalidate_all()
        self.assertEqual((self.client.credit_paid, self.other.credit_paid), (600, 400))
        self.assertEqual((self.receivable(self.client), self.receivable(self.other)), (-600, -400))
        bill = self.bill((self.cut, self.asha), client=self.other)
        bill.action_use_credit()
        self.pay(bill)
        self.assertEqual(self.receivable(self.other), 0)

    def test_gift_card(self):
        card = self.env["salon.gift.card"].browse(self.env(user=self.desk)["salon.gift.sell"].create({
            "buyer_id": self.client.id, "amount": 1500, "journal_id": self.cash.id}).action_sell()["res_id"])
        claim = self.env(user=self.desk)["salon.gift.claim"].create({"code": card.name.replace("-", " "), "client_id": self.other.id})
        claim.action_claim()
        self.env.invalidate_all()
        self.assertEqual((card.state, self.other.credit_paid), ("claimed", 1500))
        self.assertEqual((self.receivable(self.client), self.receivable(self.other)), (0, -1500))
        with self.assertRaises(UserError):
            claim.action_claim()

    def test_deposit(self):
        booking = self.book((self.cut, self.asha, 10))
        context = booking.action_deposit()["context"]
        self.env["salon.topup"].with_context(context).create({"amount": 300, "journal_id": self.cash.id}).action_topup()
        self.env.invalidate_all()
        self.assertEqual((booking.deposit, self.client.credit_paid), (300, 300))

    def test_cashback_and_referral(self):
        self.branch.write({"cashback_percent": 10, "referral_bonus": 250})
        self.client.referred_by_id = self.other
        self.bill((self.cut, self.asha), finish=True)
        self.env.invalidate_all()
        self.assertEqual((self.client.credit_bonus, self.other.credit_bonus), (118, 250))
        self.bill((self.cut, self.asha), finish=True)
        self.env.invalidate_all()
        self.assertEqual(self.other.credit_bonus, 250)

    def test_credit_list_filter(self):
        Credit = self.env["salon.credit"]
        self.topup(500)
        Credit._give_bonus(self.client, 100, "goodwill", "Sorry", 10)
        mine = [("client_id", "=", self.client.id)]
        self.assertEqual(Credit.search_count(mine + [("state", "=", "open")]), 2)
        self.assertEqual(Credit.search_count(mine + [("state", "!=", "open")]), 0)
        self.assertEqual(Credit.search_count(mine + [("state", "in", ["open", "expired"])]), 2)
        self.assertEqual(Credit.search_count(mine + [("state", "=", "used")]), 0)
        bill = self.bill((self.cut, self.asha))
        bill.action_use_credit()
        self.pay(bill)
        self.assertEqual(Credit.search_count(mine + [("state", "=", "used")]), 1)

    def test_membership(self):
        plan = self.env["salon.membership.plan"].create({"name": "Gold", "price": 5000, "months": 12, "service_discount": 20, "bonus": 500})
        self.bill((plan, self.asha), finish=True)
        self.env.invalidate_all()
        self.assertEqual((self.client.membership_id.plan_id, self.client.credit_bonus), (plan, 500))
        self.assertEqual(self.bill((self.cut, self.asha)).amount_total, 944)
        self.bill((plan, self.asha), finish=True)
        first, second = self.client.membership_ids.sorted("date_from")
        self.assertEqual(second.date_from, first.date_to + timedelta(days=1))
        with self.later(800):
            self.assertFalse(self.client._membership())
