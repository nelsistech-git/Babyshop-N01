# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import UserError


class PaymentRequestLine(models.Model):
    _inherit = 'payment.request.line'

    due_item_id = fields.Many2one(
        'payment.due.item', string='Due Item', copy=False, index=True, ondelete='set null',
        help='The "Due for Payment" row this line was created from.')
    expense_sheet_id = fields.Many2one(
        'hr.expense.sheet', string='Expense Report', copy=False, readonly=True, index=True,
        help='Set when this line settles an approved Expense report.')


class PaymentRequestExpense(models.Model):
    _inherit = 'payment.request.line'

    def _daybook_vals(self, source):
        """Make the payment entry show properly in the Day Book Journal (FS Department +
        a readable narration with Dr/Cr context)."""
        self.ensure_one()
        return {
            'fs_dept': 'accounts',
            'narration': 'Payment Request %s | %s | %s | Bank: %s | Net Tk. %s' % (
                self.request_id.name, self.partner_id.name or '', source,
                self.own_bank_id.display_name or '', '{:,.2f}'.format(self.net_payment)),
        }

    def action_create_vendor_payment(self):
        res = super().action_create_vendor_payment()
        if self.payment_move_id:
            self.payment_move_id.sudo().write(
                self._daybook_vals(self.invoice_id.name or self.invoice_ref or ''))
        return res

    def _create_expense_payment(self):
        """Mark Paid of an Expense line:
           1. post the expense report's journal entry (Dr Expense / Cr Employee Payable);
           2. payment entry  Dr Employee Payable / Cr WHT, VDS / Cr Bank, reconciled with (1)."""
        self.ensure_one()
        sheet = self.expense_sheet_id.sudo()
        company = self.company_id
        if sheet.payment_mode != 'own_account':
            raise UserError(_('Expense report %s is not paid by the employee, so it cannot be '
                              'settled through a Payment Request.') % sheet.name)
        if sheet.state == 'approve':
            sheet.with_context(pr_allow_sheet_post=True).action_sheet_move_create()
        if sheet.state not in ('post', 'done'):
            raise UserError(_('Expense report %s must be approved first.') % sheet.name)
        if 'payment_state' in sheet._fields and sheet.payment_state in ('paid', 'in_payment'):
            raise UserError(_('Expense report %s is already paid.') % sheet.name)

        self.request_id._check_payment_journals(self)
        journal, bank_account = self.own_bank_id.pr_payment_accounts()
        if self.wht_amount and not company.pr_tds_payable_account_id:
            raise UserError(_('Configure "TDS (WHT) Payable Account" in Settings > Payment Request first.'))
        if self.whvat_amount and not company.pr_vds_payable_account_id:
            raise UserError(_('Configure "VDS (WHVAT) Payable Account" in Settings > Payment Request first.'))

        payable_lines = sheet.account_move_ids.line_ids.filtered(
            lambda l: l.account_id.account_type == 'liability_payable' and not l.reconciled)
        if not payable_lines:
            raise UserError(_('No open Employee Payable line found on expense report %s.') % sheet.name)
        payable_account = payable_lines[0].account_id
        payable_partner = payable_lines[0].partner_id or self.partner_id
        settle_amount = self.bill_amount - self.deduction_amount
        open_amount = abs(sum(payable_lines.mapped('amount_residual')))
        if settle_amount - open_amount > 0.01:
            raise UserError(_('Amount %(amt).2f is more than the open payable (%(open).2f) of expense '
                              'report %(name)s.', amt=settle_amount, open=open_amount, name=sheet.name))

        ref = 'Payment Request %s - %s' % (self.request_id.name, sheet.name)
        lines = [(0, 0, {'account_id': payable_account.id, 'partner_id': payable_partner.id,
                         'name': ref, 'debit': settle_amount, 'credit': 0.0})]
        if self.wht_amount:
            lines.append((0, 0, {'account_id': company.pr_tds_payable_account_id.id,
                                 'partner_id': payable_partner.id, 'name': 'WHT (TDS) - %s' % sheet.name,
                                 'debit': 0.0, 'credit': self.wht_amount}))
        if self.whvat_amount:
            lines.append((0, 0, {'account_id': company.pr_vds_payable_account_id.id,
                                 'partner_id': payable_partner.id, 'name': 'WHVAT (VDS) - %s' % sheet.name,
                                 'debit': 0.0, 'credit': self.whvat_amount}))
        lines.append((0, 0, {'account_id': bank_account.id, 'partner_id': payable_partner.id,
                             'name': ref, 'debit': 0.0, 'credit': self.net_payment}))
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': journal.id,
            'date': self.value_date or fields.Date.context_today(self),
            'ref': '%s - %s' % (ref, self.partner_id.name), 'line_ids': lines})
        move.write(self._daybook_vals(sheet.name))
        move.action_post()
        self.payment_move_id = move.id

        new_line = move.line_ids.filtered(lambda l: l.account_id == payable_account and l.debit)
        (payable_lines + new_line).reconcile()
        sheet.invalidate_recordset()
        if 'payment_state' in sheet._fields and sheet.payment_state in ('paid', 'in_payment') \
                and sheet.state == 'post':
            sheet.write({'state': 'done'})
        sheet.message_post(body=_('Paid through Payment Request %s (entry %s).')
                           % (self.request_id.name, move.name))


class PaymentRequest(models.Model):
    _inherit = 'payment.request'

    def action_mark_paid(self):
        res = super().action_mark_paid()
        # rows of a paid request leave "Due for Payment"; let each source record know
        self.sudo().line_ids.due_item_id._settle_source()
        return res

    def _check_payment_journals(self, lines):
        """Expense lines need the bank (Debit A/C) just like vendor-bill lines."""
        super()._check_payment_journals(lines)
        problems = []
        for line in lines.filtered(lambda l: l.expense_sheet_id and not l.payment_move_id):
            label = line.partner_id.name or '(no employee)'
            if not line.own_bank_id:
                problems.append('%s: select the "Debit A/C"' % label)
                continue
            journal, account = line.own_bank_id.pr_payment_accounts()
            if not journal or not account:
                problems.append('%s: no bank journal / default account for Debit A/C %s'
                                % (label, line.own_bank_id.display_name))
        if problems:
            raise UserError('The bank to credit cannot be found:\n- %s' % '\n- '.join(problems))

    def action_create_vendor_payments(self):
        res = super().action_create_vendor_payments()
        # Expense reports: post the report's journal entry now (it was not posted in Expenses),
        # then Dr Employee Payable / Cr Bank, reconciled with the report.
        for rec in self:
            for line in rec.line_ids.filtered(lambda l: l.expense_sheet_id and not l.payment_move_id):
                line._create_expense_payment()
        return res
