# -*- coding: utf-8 -*-
from odoo.tests import Form, tagged

from .common import SalonCommon


@tagged("post_install", "-at_install")
class TestScreens(SalonCommon):

    def test_all_views_load(self):
        """Every action in the app menu opens for the people who see it."""
        root = self.env.ref("scidecs_salon.menu_scidecs_salon_root")
        for user in (self.stylist, self.desk, self.boss):
            env = self.env(user=user)
            for menu in env["ir.ui.menu"].search([("id", "child_of", root.id), ("id", "in", list(env["ir.ui.menu"]._visible_menu_ids()))]):
                action = menu.sudo().action
                if not action or action._name != "ir.actions.act_window" or not action.res_model.startswith("salon."):
                    continue
                views = [(False, mode) for mode in action.view_mode.split(",")] + [(False, "search")]
                with self.subTest(user=user.login, menu=menu.name):
                    env[action.res_model].get_views(views)

    def test_booking_form(self):
        with Form(self.env(user=self.desk)["salon.booking"]) as form:
            form.client_id = self.client
            with form.line_ids.new() as line:
                line.service_id = self.cut
                self.assertEqual((line.minutes, line.price), (60, 1000))
                line.start = self.at(10)
                line.staff_id = self.asha
            with form.line_ids.new() as line:
                line.service_id = self.cut
                self.assertEqual(line.start, self.at(11))
                line.staff_id = self.ravi
        self.assertEqual(form.record.amount, 2000)

    def test_bill_form(self):
        with Form(self.env(user=self.desk)["salon.bill"]) as form:
            form.client_id = self.client
            with form.line_ids.new() as line:
                line.service_id = self.cut
                line.staff_id = self.asha
            with form.line_ids.new() as line:
                line.kind = "product"
                line.product_id = self.shampoo
                line.quantity = 2
            with form.line_ids.new() as line:
                line.kind = "tip"
                line.price_unit = 50
            self.assertEqual(form.amount_total, 2410)
        self.assertEqual(form.record.amount_total, 2410)

    def test_booking_wizard_form(self):
        with Form(self.env(user=self.desk)["salon.book"]) as form:
            form.client_id = self.client
            form.day = self.tomorrow
            form.service_ids.add(self.cut)
            self.assertTrue(len(form.time_ids))
        form.record.action_book_first()

    def test_payment_dialog(self):
        bill = self.bill((self.cut, self.asha), user=self.desk)
        with Form(self.env(user=self.desk)["salon.payment"].with_context(default_bill_id=bill.id)) as form:
            self.assertEqual((form.balance, form.left), (1180, 0))
        form.record.action_pay_finish()
        self.assertEqual(bill.state, "done")

    def test_suggestions(self):
        self.cut.addon_ids = self.colour
        booking = self.book((self.cut, self.asha, 10), user=self.desk)
        self.assertEqual(booking.suggestion_ids, self.colour)
        self.colour.with_user(self.desk).with_context(booking_id=booking.id).action_add_to_booking()
        line = booking.line_ids.filtered("upsell")
        self.assertEqual((line.start, line.staff_id, line.sold_by_id), (self.at(11), self.asha, self.asha))

    def test_reports_render(self):
        bill = self.bill((self.cut, self.asha), finish=True)
        card = self.env["salon.gift.card"]._sell(self.client, 500, self.cash, "Mina")
        self.asha.plan_id = self.env["salon.pay.plan"].create({"name": "P"})
        statement = self.env["salon.pay.statement"].create({"staff_id": self.asha.id})
        statement.action_calculate()
        for user, name, record, text in ((self.desk, "bill_document", bill, "not a tax invoice"), (self.desk, "gift_card_document", card, card.name),
                                         (self.boss, "statement_document", statement, "To pay")):
            html = self.env["ir.actions.report"].with_user(user)._render_qweb_html("scidecs_salon." + name, record.ids)[0].decode()
            self.assertIn(text, html)
