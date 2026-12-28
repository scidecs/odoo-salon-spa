# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools.convert import convert_file


@tagged("post_install", "-at_install")
class TestDemo(TransactionCase):
    """The demo salon loads, whatever the hour, and the starter list fills an empty salon."""

    def setUp(self):
        super().setUp()
        if self.env["salon.booking"].search_count([]):
            self.skipTest("Needs an empty salon.")

    def _load(self, hours=0):
        now = fields.Datetime.now() + timedelta(hours=hours)
        with patch.object(type(self.env["salon.branch"]), "_now", lambda branch: now):
            convert_file(self.env, "scidecs_salon", "demo/salon_demo.xml", {}, "init", noupdate=True)
            data = self.env["salon.board"].get_data()
        self.assertGreaterEqual(sum(len(c["items"]) for c in data["columns"]), 11)

    def test_demo(self):
        self._load()

    def test_demo_other_hour(self):
        self._load(11)

    def test_starter_services(self):
        self.env["salon.service"].search([]).unlink()
        self.assertTrue(self.env["salon.board"].load_starter())
        count = self.env["salon.service"].search_count([])
        self.assertGreater(count, 10)
        self.assertFalse(self.env["salon.board"].load_starter())
        self.assertEqual(self.env["salon.service"].search_count([]), count)


@tagged("post_install", "-at_install")
class TestCron(TransactionCase):

    def test_scheduled_actions_repeat(self):
        for name in ("cron_salon_remind", "cron_scidecs_usage"):
            cron = self.env.ref("scidecs_salon." + name)
            self.assertTrue(cron.active)
            if "numbercall" in cron._fields:
                self.assertEqual(cron.numbercall, -1)
