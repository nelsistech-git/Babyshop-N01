from markupsafe import escape

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


from .amount_words import _amount_to_words_bdt
from .base import G_ACCOUNTANT, G_SUPERVISOR


class EmployeeAdvance(models.Model):
    _name = 'employee.advance'
    _description = 'Employee Advance'
    _inherit = ['employee.advance.base', 'mail.thread', 'mail.activity.mixin']
    _order = 'date desc, id desc'

    name = fields.Char(default='New', copy=False, readonly=True)
    employee_id = fields.Many2one(
        'hr.employee', required=True, tracking=True,
        default=lambda self: self.env.user.employee_id)
    job_title = fields.Char(related='employee_id.job_title', string='Designation')
    department_id = fields.Many2one(
        related='employee_id.department_id', store=True, string='Department')
    work_contact_id = fields.Many2one(related='employee_id.work_contact_id', string='Work Contact')
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(default=fields.Date.context_today, required=True)
    purpose = fields.Char(required=True)
    amount = fields.Monetary(string='Advance Amount', required=True, tracking=True)
    journal_id = fields.Many2one(
        'account.journal', string='Journal', required=True,
        domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
        default=lambda self: self._default_journal())
    advance_account_id = fields.Many2one(
        'account.account', string='Advance Head', required=True, tracking=True,
        domain="[('company_id', '=', company_id), ('deprecated', '=', False)]",
        default=lambda self: self._account_by_code('666'),
        help='Chart of Accounts head used to hold the advance (e.g. 666 Advance Against Expenses).')
    cash_account_id = fields.Many2one(
        'account.account', string='Paid From (Cash/Bank)',
        domain="[('company_id', '=', company_id), ('deprecated', '=', False)]",
        default=lambda self: self._account_by_code('701'),
        help='Chart of Accounts head the cash is paid from (e.g. 701 Cash in Hand).')
    remark = fields.Text(help='Reason when a request is returned.')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Supervisor Review'),
        ('approved', 'Accounts Review'),
        ('paid', 'Advance Paid'),
        ('cancel', 'Cancelled'),
    ], default='draft', tracking=True, copy=False)
    payment_move_id = fields.Many2one('account.move', string='Advance Entry', readonly=True, copy=False)
    amount_in_words = fields.Char(string='Amount in Word', compute='_compute_amount_in_words')

    @api.depends('amount')
    def _compute_amount_in_words(self):
        for rec in self:
            rec.amount_in_words = _amount_to_words_bdt(rec.amount)

    @api.constrains('amount')
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError(_('Advance amount must be greater than zero.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('employee.advance') or 'New'
        return super().create(vals_list)

    def unlink(self):
        if any(rec.state not in ('draft', 'cancel') for rec in self):
            raise UserError(_('Only draft or cancelled advances can be deleted.'))
        return super().unlink()

    # Level 1: Employee
    def action_submit(self):
        self._check_state('draft')
        self.write({'state': 'submitted', 'remark': False})

    # Level 2: Supervisor
    def action_approve(self):
        self._check_group(G_SUPERVISOR)
        self._check_state('submitted')
        self.write({'state': 'approved', 'remark': False})

    # Return (Supervisor or Accounts), remark required
    def action_return(self):
        for rec in self:
            if rec.state not in ('submitted', 'approved'):
                raise UserError(_('%s cannot be returned in this state.', rec.name))
            if not (rec.remark or '').strip():
                raise UserError(_('Write a remark before returning.'))
            rec._check_group(G_SUPERVISOR if rec.state == 'submitted' else G_ACCOUNTANT)
            rec.message_post(body=escape(_('Returned: %s', rec.remark)))
            rec.state = 'draft'

    # Level 3: Accounts (final check and post): Dr Advance head / Cr Cash
    def action_pay(self):
        self._check_group(G_ACCOUNTANT)
        self._check_state('approved')
        for rec in self:
            if not rec.cash_account_id:
                raise UserError(_('Select the Paid From (Cash/Bank) account in the Accounting tab.'))
            rec._ensure_reconcile(rec.advance_account_id)
            partner = rec._get_partner()
            name = _('Advance %s', rec.name)
            move = rec._create_move([
                rec._line(name, rec.advance_account_id, partner, debit=rec.amount),
                rec._line(name, rec.cash_account_id, partner, credit=rec.amount),
            ])
            rec.write({'payment_move_id': move.id, 'state': 'paid', 'remark': False})

    def action_cancel(self):
        self._check_state('draft', 'submitted', 'approved')
        self.write({'state': 'cancel'})

    def action_draft(self):
        self._check_state('cancel')
        self.write({'state': 'draft'})

    # ------------------------------------------------------------------
    # Above the limit: Due for Payment -> Payment Request -> bank
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Advance Paid -> Draft
    # ------------------------------------------------------------------
    def action_reset_paid_to_draft(self):
        """Accounts takes a paid advance back to Draft. The advance entry is reversed (the original
        stays for the audit trail). Not possible once the advance is adjusted or when it was paid
        from the bank through a Payment Request."""
        self._check_group(G_ACCOUNTANT)
        for rec in self:
            if rec.state != 'paid':
                raise UserError(_('%s is not in Advance Paid state.', rec.name))
            move = rec.payment_move_id.sudo()
            if move and move.state == 'posted':
                head_lines = move.line_ids.filtered(lambda l: l.account_id == rec.advance_account_id)
                if any(l.reconciled or l.matched_debit_ids or l.matched_credit_ids for l in head_lines):
                    raise UserError(_(
                        '%s is already adjusted against an expense, so it cannot be reset to Draft. '
                        'Undo the adjustment first.', rec.name))
                reversal = move._reverse_moves(
                    [{'ref': _('Reversal of: %s', move.name), 'date': fields.Date.context_today(rec)}],
                    cancel=True)
                rec.message_post(body=escape(_(
                    'Reset to Draft. Advance entry %(old)s reversed by %(new)s.',
                    old=move.name, new=', '.join(reversal.mapped('name')))))
            rec.write({'state': 'draft', 'payment_move_id': False, 'remark': False})

    # ------------------------------------------------------------------
    # Print
    # ------------------------------------------------------------------
    def action_print_advance_claim(self):
        return self.env.ref('employee_advance.action_report_advance_claim').report_action(self)
