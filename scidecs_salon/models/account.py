# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import formatLang

from . import compat

NOT_PAID = ("draft", "canceled", "cancel", "rejected")  # "cancel" is Odoo 17
SEES = "scidecs_salon.group_salon_reception,account.group_account_invoice"


class AccountMove(models.Model):
    _inherit = "account.move"

    salon_bill_id = fields.Many2one("salon.bill", string="Salon Bill", readonly=True, copy=False, index="btree_not_null",
                                    groups=SEES)


class AccountPayment(models.Model):
    _inherit = "account.payment"

    salon_bill_id = fields.Many2one("salon.bill", string="Salon Bill", readonly=True, copy=False, index="btree_not_null",
                                    groups=SEES)

    if compat.ODOO_MAJOR < 18:  # called "ref" on the journal entry there
        memo = fields.Char(related="move_id.ref", string="Memo", readonly=False)

    def _salon_party_line(self):
        """The receivable or payable line of a payment."""
        return self.sudo().move_id.line_ids.filtered(
            lambda l: l.account_id.account_type in ("asset_receivable", "liability_payable"))


class SalonBranch(models.Model):
    _inherit = "salon.branch"

    def _money(self, amount):
        return formatLang(self.env, amount, currency_obj=self.currency_id)

    def _pay(self, partner, amount, journal, memo, inbound=True, supplier=False, **extra):
        """Record money received or given back as a posted Odoo payment.

        Reception has no accounting rights, so this runs with sudo after the checks of the calling method.
        """
        self.ensure_one()
        company, currency = self.company_id, self.currency_id
        if currency.compare_amounts(amount, 0) <= 0:
            raise UserError(self.env._("Enter an amount above zero."))
        journal = journal.sudo()
        if journal.company_id != company or journal.type not in ("cash", "bank", "credit"):
            raise UserError(self.env._("Choose a cash, bank or card journal of %s.", company.name))
        if journal.currency_id and journal.currency_id != currency:
            raise UserError(self.env._("%s uses another currency.", journal.name))
        direction = "inbound" if inbound else "outbound"
        payment = self.env["account.payment"].sudo().with_company(company).create(dict({
            "payment_type": direction, "partner_type": "supplier" if supplier else "customer", "partner_id": partner.id,
            "amount": amount, "currency_id": currency.id, "journal_id": journal.id, "date": self._today(), "memo": memo},
            **extra))
        if compat.ODOO_MAJOR < 18:
            if payment.salon_bill_id:
                payment.move_id.salon_bill_id = payment.salon_bill_id
        elif not payment.outstanding_account_id:
            payment.outstanding_account_id = payment._get_outstanding_account(direction)
        payment.action_post()
        return payment

    def _general_journal(self):
        self.ensure_one()
        journal = self.sudo().pay_journal_id or self.env["account.journal"].sudo().search(
            [("type", "=", "general"), ("company_id", "=", self.company_id.id)], limit=1)
        if not journal:
            raise UserError(self.env._("Create a journal of type Miscellaneous for %s first.", self.company_id.name))
        return journal

    def _move_advance(self, line, partner, amount, memo):
        """Hand part of a customer's advance to another customer. Returns the new receivable line."""
        self.ensure_one()
        line = line.sudo()
        move = self.env["account.move"].sudo().with_company(self.company_id).create({
            "move_type": "entry", "journal_id": self._general_journal().id, "date": self._today(), "ref": memo,
            "line_ids": [(0, 0, {"name": memo, "account_id": line.account_id.id, "partner_id": who.id, "debit": debit,
                                 "credit": credit})
                         for who, debit, credit in ((line.partner_id, amount, 0.0), (partner, 0.0, amount))]})
        move.action_post()
        (line | move.line_ids.filtered("debit")).reconcile()
        return move.line_ids.filtered("credit")
