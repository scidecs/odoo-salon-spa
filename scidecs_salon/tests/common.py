# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

from ..models import compat


class SalonCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id,
                            compat.OWN_GROUPS_FIELD: [(4, cls.env.ref("scidecs_salon.group_salon_manager").id)]})
        env = cls.env
        cls.branch = env["salon.branch"]._get(cls.company)
        cls.branch.write({"tz": "Asia/Kolkata", "open_from": 9, "open_to": 20, "pay_account_id": cls.company_data["default_account_expense"].id})
        cls.tomorrow = cls.branch._today() + timedelta(days=1)
        cls.tax18 = env["account.tax"].create({"name": "T18", "amount": 18, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.tax5 = env["account.tax"].create({"name": "T5", "amount": 5, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.cut_skill, cls.colour_skill, cls.massage_skill = env["salon.skill"].create([{"name": n} for n in ("Cut", "Colour", "Massage")])
        cls.senior = env["salon.grade"].create({"name": "Senior"})
        cls.hair = env["salon.service.category"].create({"name": "Hair", "kind": "hair"})
        cls.spa = env["salon.service.category"].create({"name": "Spa", "kind": "spa"})
        cls.tube = env["product.product"].create(dict(compat.storable_values(env), name="Tube", standard_price=100))
        cls.shampoo = env["product.product"].create(dict(compat.storable_values(env), name="Shampoo", standard_price=200, list_price=500, taxes_id=[(6, 0, cls.tax18.ids)]))
        cls.cut = cls._service("Cut", cls.hair, 1000, 60, cls.cut_skill)
        cls.colour = cls._service("Colour", cls.hair, 2000, 120, cls.colour_skill, set_after=30, set_minutes=60, material_ids=[(0, 0, {"product_id": cls.tube.id, "quantity": 2})])
        cls.massage = cls._service("Massage", cls.spa, 3000, 60, cls.massage_skill, clean_minutes=15, room_kind="room")
        cls.room = env["salon.room"].create({"name": "Lotus", "kind": "room", "branch_id": cls.branch.id})
        cls.asha = cls._staff("Asha", cls.cut_skill | cls.colour_skill, gender="female")
        cls.ravi = cls._staff("Ravi", cls.cut_skill, gender="male")
        cls.tara = cls._staff("Tara", cls.massage_skill, gender="female")
        cls.client = env["salon.client"].create({"name": "Client One", "phone": "+91 90000 12345", "company_id": cls.company.id})
        cls.other = env["salon.client"].create({"name": "Client Two", "company_id": cls.company.id})
        cls.cash = cls.company_data["default_journal_cash"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.desk = cls._user("salon_desk", "reception")
        cls.boss = cls._user("salon_boss", "manager")
        cls.stylist = cls._user("salon_stylist", "staff")
        cls.asha.user_id = cls.stylist

    @classmethod
    def _user(cls, login, group):
        return new_test_user(cls.env, login=login, groups="scidecs_salon.group_salon_" + group, company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    @classmethod
    def _service(cls, name, category, price, minutes, skill, **vals):
        return cls.env["salon.service"].create(dict({"name": name, "category_id": category.id, "price": price, "minutes": minutes, "skill_ids": [(6, 0, skill.ids)],
                                                     "tax_ids": [(6, 0, cls.tax18.ids)], "company_id": cls.company.id}, **vals))

    @classmethod
    def _staff(cls, name, skills, **vals):
        return cls.env["salon.staff"].create(dict({"name": name, "skill_ids": [(6, 0, skills.ids)], "branch_ids": [(6, 0, cls.branch.ids)], "company_id": cls.company.id}, **vals))

    def at(self, hour, day=None):
        return self.branch._at(day or self.tomorrow, hour)

    def book(self, *lines, client=None, user=None, **vals):
        """lines: (service, staff, hour) or a dict."""
        env = self.env(user=user) if user else self.env
        return env["salon.booking"].create(dict({
            "client_id": (client or self.client).id, "branch_id": self.branch.id,
            "line_ids": [(0, 0, l if isinstance(l, dict) else {"service_id": l[0].id, "staff_id": l[1].id, "start": self.at(l[2])}) for l in lines]}, **vals))

    def bill(self, *lines, client=None, user=None, finish=False, **vals):
        """lines: (service or product, staff) or a dict."""
        env, out = self.env(user=user) if user else self.env, []
        for l in lines:
            if not isinstance(l, dict):
                item, staff = l
                kind = {"salon.service": "service", "product.product": "product", "salon.package": "package", "salon.membership.plan": "membership"}[item._name]
                l = {"kind": kind, {"service": "service_id", "product": "product_id", "package": "package_id", "membership": "plan_id"}[kind]: item.id, "staff_id": staff.id}
            out.append((0, 0, l))
        bill = env["salon.bill"].create(dict({"client_id": (client or self.client).id, "branch_id": self.branch.id, "line_ids": out}, **vals))
        if finish:
            self.pay(bill)
        return bill

    def pay(self, bill, journal=None):
        if bill.balance > 0:
            bill._register_payment(bill.balance, journal or self.cash)
        bill.action_finish()
        self.assertEqual(bill.state, "done")
        self.check_invoice(bill)
        return bill

    def check_invoice(self, bill):
        move = bill.sudo().invoice_id
        if move:
            self.assertEqual(move.state, "posted")
            self.assertAlmostEqual(move.amount_total, bill.amount_total, 2)
            self.assertAlmostEqual(move.amount_untaxed, bill.amount_untaxed, 2)
            self.assertAlmostEqual(move.amount_residual, max(bill.balance, 0), 2)

    def topup(self, amount=5000, client=None, **kw):
        return self.env["salon.credit"]._topup(client or self.client, amount, self.cash, **kw)

    def receivable(self, client):
        """What accounting says the client owes; below zero is an advance."""
        lines = self.env["account.move.line"].search([("partner_id", "=", client.partner_id.id), ("account_id.account_type", "=", "asset_receivable"), ("parent_state", "=", "posted")])
        return round(sum(lines.mapped("balance")), 2)

    def stock(self, product):
        self.env.invalidate_all()
        return product.with_context(location=self.branch._stock_location().id).qty_available

    def later(self, days):
        """Pretend some days have passed."""
        self.env.invalidate_all()
        now = fields.Datetime.now() + timedelta(days=days)
        return patch.object(type(self.env["salon.branch"]), "_now", lambda branch: now)
