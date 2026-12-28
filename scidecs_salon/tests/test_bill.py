# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from ..models import compat
from .common import SalonCommon


@tagged("post_install", "-at_install")
class TestBill(SalonCommon):

    def _credit_invoice(self, bill):
        """The accountant credits the invoice in full."""
        move = bill.sudo().invoice_id
        wizard = self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=move.ids).create({"journal_id": move.journal_id.id})
        wizard.modify_moves() if hasattr(wizard, "modify_moves") else wizard.refund_moves()
        self.env.invalidate_all()

    def test_visit_to_invoice(self):
        booking = self.book((self.cut, self.asha, 10), user=self.desk)
        booking.action_arrived()
        booking.action_start()
        bill = self.env["salon.bill"].with_user(self.desk).browse(booking.action_bill()["res_id"])
        self.assertEqual((booking.state, bill.amount_total, bill.line_ids.staff_id), ("done", 1180, self.asha))
        wizard = self.env(user=self.desk)["salon.payment"].with_context(default_bill_id=bill.id).create({
            "line_ids": [(0, 0, {"journal_id": self.cash.id, "amount": 180}), (0, 0, {"journal_id": self.bank.id, "amount": 1000})]})
        wizard.action_pay_finish()
        self.assertEqual((bill.state, bill.balance, len(bill.payment_ids)), ("done", 0, 2))
        self.check_invoice(bill)
        self.assertEqual(self.receivable(self.client), 0)
        self.assertEqual(booking.action_bill()["res_id"], bill.id)

    def test_products_leave_stock(self):
        before = self.stock(self.shampoo)
        self.bill({"kind": "product", "product_id": self.shampoo.id, "quantity": 2, "staff_id": self.asha.id}, finish=True)
        self.assertEqual(self.stock(self.shampoo), before - 2)

    def test_pay_later_limit(self):
        bill = self.bill((self.cut, self.asha), user=self.desk)
        with self.assertRaises(UserError):
            bill.action_finish()
        self.client.with_user(self.boss).pay_later_limit = 1180
        bill.action_finish()
        self.env.invalidate_all()
        self.assertEqual((bill.balance, self.client.owes), (1180, 1180))
        self.env.invalidate_all()
        second = self.bill((self.cut, self.asha), user=self.desk)
        with self.assertRaises(UserError):
            second.action_finish()
        bill._register_payment(1180, self.cash)
        self.assertEqual(bill.balance, 0)
        self.assertEqual(self.receivable(self.client), 0)

    def test_walk_in_counts_as_a_visit(self):
        self.cut.repeat_days = 30
        self.bill((self.shampoo, self.asha), finish=True)
        self.assertEqual(self.client.visit_count, 0)
        bill = self.bill((self.cut, self.asha), finish=True)
        self.assertEqual((self.client.visit_count, self.client.last_visit), (1, bill.visit_at))
        self.assertTrue(self.client.due_date)
        booking = self.book((self.cut, self.asha, 10))
        booking.action_finish()
        self.pay(self.env["salon.bill"].browse(booking.action_bill()["res_id"]))
        self.assertEqual(self.client.visit_count, 2)

    def test_overpaying_is_refused(self):
        bill = self.bill((self.cut, self.asha))
        with self.assertRaises(UserError):
            bill._register_payment(2000, self.cash)

    def test_discount_limit(self):
        bill = self.bill((self.cut, self.asha), user=self.desk)
        bill.line_ids.discount = 10
        self.assertEqual(bill.amount_total, 1062)
        with self.assertRaises(AccessError):
            bill.line_ids.discount = 11
        with self.assertRaises(AccessError):
            bill.line_ids.price_unit = 500
        bill.with_user(self.boss).line_ids.discount = 50
        self.pay(bill)

    def test_prices_with_tax_inside(self):
        values = {"price_include_override": "tax_included"} if "price_include_override" in self.tax18._fields else {"price_include": True}
        if compat.ODOO_MAJOR >= 20:
            self.company.account_price_include = "tax_included"
        else:
            self.tax18.write(values)
        bill = self.bill((self.cut, self.asha), (self.shampoo, self.asha))
        self.assertEqual(bill.amount_total, 1500)
        bill.line_ids[0].discount = 33.33
        self.topup(300)
        self.env["salon.credit"]._give_bonus(self.client, 100, "goodwill", "Sorry")
        self.env.invalidate_all()
        bill.action_use_credit()
        self.assertAlmostEqual(bill.bonus_applied, 100, delta=0.05)
        self.pay(bill)

    def test_odd_amounts_match_the_invoice(self):
        for price, discount, quantity in ((333.33, 7, 3), (99.99, 12.5, 7), (1, 33.33, 1), (1234.56, 0.01, 2)):
            self.shampoo.lst_price = price
            self.pay(self.bill({"kind": "product", "product_id": self.shampoo.id, "quantity": quantity, "discount": discount}, (self.cut, self.asha)))

    def test_package(self):
        package = self.env["salon.package"].create({"name": "5 Cuts", "price": 4000, "tax_ids": [(6, 0, self.tax18.ids)], "line_ids": [(0, 0, {"service_ids": [(6, 0, self.cut.ids)], "sessions": 5})]})
        self.assertEqual(package.saving, 1000)
        self.bill((package, self.asha), finish=True)
        sold = self.client.package_ids
        self.assertEqual((sold.left, sold.line_ids.value), (5, 800))
        booking = self.book((self.cut, self.asha, 10))
        booking.action_finish()
        bill = self.env["salon.bill"].browse(booking.action_bill()["res_id"])
        self.assertEqual((bill.amount_total, sold.left), (0, 4))
        bill.action_finish()
        self.assertFalse(bill.invoice_id)
        self.assertEqual(sum(bill.commission_ids.mapped("sales")), 800)

    def test_package_sessions_run_out(self):
        package = self.env["salon.package"].create({"name": "1 Cut", "price": 900, "line_ids": [(0, 0, {"service_ids": [(6, 0, self.cut.ids)], "sessions": 1})]})
        self.bill((package, self.asha), finish=True)
        line = {"kind": "service", "service_id": self.cut.id, "staff_id": self.asha.id, "package_line_id": self.client.package_ids.line_ids.id}
        first = self.bill(line)
        with self.assertRaises(Exception), self.env.cr.savepoint(), mute_logger("odoo.sql_db"):
            self.bill(line)
            self.env.flush_all()
        self.env.invalidate_all()
        first.action_cancel()
        self.assertEqual(self.client.package_ids.left, 1)
        with self.assertRaises(ValidationError):
            self.bill(line, client=self.other)

    def test_package_expiry(self):
        package = self.env["salon.package"].create({"name": "Short", "price": 900, "valid_days": 10, "line_ids": [(0, 0, {"service_ids": [(6, 0, self.cut.ids)], "sessions": 2})]})
        self.bill((package, self.asha), finish=True)
        self.assertTrue(self.client._package_lines(self.cut))
        with self.later(11):
            self.assertFalse(self.client._package_lines(self.cut))

    def test_reopen_puts_everything_back(self):
        self.topup(500)
        self.env["salon.credit"]._give_bonus(self.client, 200, "goodwill", "Sorry")
        self.branch.cashback_percent = 5
        before = self.stock(self.shampoo)
        bill = self.bill((self.cut, self.asha), (self.shampoo, self.asha))
        self.env.invalidate_all()
        bill.action_use_credit()
        self.pay(bill)
        self.env.invalidate_all()
        self.assertAlmostEqual(self.client.credit_paid, 0)
        self.assertGreater(self.client.credit_bonus, 0)
        with self.assertRaises(UserError):
            bill.action_reopen()
        with self.assertRaises(AccessError):
            bill.with_user(self.desk).action_reopen()
        self._credit_invoice(bill)
        bill.with_user(self.boss).action_reopen()
        self.env.invalidate_all()
        self.assertEqual((bill.state, self.client.credit_paid, self.client.credit_bonus), ("draft", 500, 200))
        self.assertEqual(self.stock(self.shampoo), before)
        self.assertFalse(bill.commission_ids)
        self.pay(bill)

    def test_closed_bill_stays_as_it_is(self):
        bill = self.bill((self.cut, self.asha), finish=True).with_user(self.boss)
        with self.assertRaises(UserError):
            bill.line_ids.price_unit = 1
        with self.assertRaises(UserError):
            bill.client_id = self.other
        with self.assertRaises(UserError):
            bill.unlink()
        with self.assertRaises(AccessError):
            bill.state = "draft"

    def test_company_pays_for_its_people(self):
        firm = self.env["salon.client"].create({"name": "Firm"})
        family = self.env["salon.family"].create({"name": "Firm Staff", "kind": "corporate", "payer_id": firm.id, "discount": 10, "share_credit": False})
        self.client.family_id = family
        bill = self.bill((self.cut, self.asha))
        self.assertEqual((bill.partner_id, bill.amount_total), (firm.partner_id, 1062))
        self.pay(bill)
        self.assertEqual(bill.invoice_id.partner_id, firm.partner_id)
