# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class SecureGuardBrowserCredentialWizard(models.TransientModel):
    """Shows a one-time secret (temporary password or MFA secret) exactly once.

    The plaintext lives only in this transient row, only until the dialog is closed (or
    15 minutes pass: see ``_cron_purge``). The account itself stores a hash / ciphertext, so
    after that nobody - including administrators - can read the value again.
    """

    _name = 'secure.guard.browser.credential.wizard'
    _description = 'One-time Credential'

    user_id = fields.Many2one('secure.guard.browser.user', required=True, readonly=True,
                              ondelete='cascade')
    login = fields.Char(related='user_id.login')
    kind = fields.Selection([('temp_password', 'Temporary password'), ('mfa', 'MFA secret')],
                            required=True, readonly=True)
    secret_text = fields.Char(readonly=True)
    extra_text = fields.Char(string='Authenticator link', readonly=True)
    valid_hours = fields.Integer(compute='_compute_valid_hours')

    @api.depends('user_id')
    def _compute_valid_hours(self):
        for wiz in self:
            wiz.valid_hours = wiz.user_id._policy().temp_password_hours if wiz.user_id else 0

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su or self.env.user.has_group(
                'secure_guard_browser.group_browser_manager')):
            raise AccessError(_('Only browser-user managers can do this.'))
        return super().create(vals_list)

    def action_close(self):
        self.ensure_one()
        self.write({'secret_text': False, 'extra_text': False})
        return {'type': 'ir.actions.act_window_close'}

    @api.model
    def _cron_purge(self):
        # Secrets shown once must not linger in the database.
        self.env.cr.execute(
            'UPDATE secure_guard_browser_credential_wizard SET secret_text = NULL, '
            'extra_text = NULL WHERE (secret_text IS NOT NULL OR extra_text IS NOT NULL) '
            'AND create_date < %s', [fields.Datetime.now() - timedelta(minutes=15)])
