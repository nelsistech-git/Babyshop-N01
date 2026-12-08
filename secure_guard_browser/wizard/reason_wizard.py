# -*- coding: utf-8 -*-
from odoo import fields, models


class SecureGuardBrowserReasonWizard(models.TransientModel):
    """Suspending, disabling and mass-revoking sessions always carry a written reason."""

    _name = 'secure.guard.browser.reason.wizard'
    _description = 'Browser User Action Reason'

    user_id = fields.Many2one('secure.guard.browser.user', required=True, readonly=True,
                              ondelete='cascade')
    action = fields.Selection(
        [('suspend', 'Suspend account'), ('disable', 'Disable account'),
         ('revoke_sessions', 'Revoke all sessions')], required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        user = self.user_id
        if self.action == 'suspend':
            user.action_suspend(reason=self.reason)
        elif self.action == 'disable':
            user.action_disable(reason=self.reason)
        else:
            user.action_revoke_sessions(reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}
