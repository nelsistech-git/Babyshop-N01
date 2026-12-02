# -*- coding: utf-8 -*-
import difflib
import re

from odoo import api, fields, models

_NOISE = re.compile(r'\b(plc|ltd|limited|bank|branch|journal|a/c|account)\b')


def _norm(text):
    text = re.sub(r'[^a-z0-9 ]+', ' ', (text or '').lower())
    return re.sub(r'\s+', ' ', _NOISE.sub(' ', text)).strip()


class ResPartnerBank(models.Model):
    _inherit = 'res.partner.bank'

    pr_journal_id = fields.Many2one(
        'account.journal', string='Payment Request Bank Journal', copy=False,
        domain="[('type', '=', 'bank')]",
        help='The Accounting bank journal that is CREDITED (its Default Account) when a Payment '
             'Request line with this account as "Debit A/C" is paid. Filled automatically when '
             'the account is created (journal linked to this account, journal named after the '
             'account number, or the journal named like the bank). You can always change it by hand.')

    def _pr_guess_journal(self):
        """Best matching bank journal for this account, or an empty recordset when it is not
        unique (then the user selects it manually)."""
        self.ensure_one()
        company = self.company_id or self.env.company
        Journal = self.env['account.journal'].sudo()
        journals = Journal.search([('type', '=', 'bank'), ('company_id', '=', company.id)])
        if not journals:
            return Journal
        # 1. the journal that is linked to this very account
        linked = journals.filtered(lambda j: j.bank_account_id == self)
        if len(linked) == 1:
            return linked
        # 2. journal (or its GL account) named after the account number
        number = (self.acc_number or '').strip()
        if number:
            by_number = journals.filtered(
                lambda j: number in (j.name or '') or number in (j.default_account_id.name or '')
                or number in (j.default_account_id.code or ''))
            if len(by_number) == 1:
                return by_number
        # 3. journal named like the bank (tolerates spelling slips such as Cylon / Ceylon)
        bank_name = _norm(self.bank_id.name)
        if bank_name:
            scored = [(difflib.SequenceMatcher(None, bank_name, _norm(j.name)).ratio(), j)
                      for j in journals]
            close = [j for score, j in scored if score >= 0.85]
            if len(close) == 1:
                return close[0]
        return Journal

    @api.model_create_multi
    def create(self, vals_list):
        banks = super().create(vals_list)
        company_partners = self.env['res.company'].sudo().search([]).mapped('partner_id')
        for bank in banks.filtered(lambda b: not b.pr_journal_id and b.partner_id in company_partners):
            bank.pr_journal_id = bank._pr_guess_journal()
        return banks

    @api.onchange('acc_number', 'bank_id')
    def _onchange_pr_journal_guess(self):
        for bank in self:
            if not bank.pr_journal_id and (bank.acc_number or bank.bank_id):
                bank.pr_journal_id = bank._pr_guess_journal()

    def pr_payment_accounts(self):
        """(journal, bank GL account) credited when a request line debiting this account is paid."""
        self.ensure_one()
        journal = self.pr_journal_id or self._pr_guess_journal()
        return journal, journal.default_account_id
