# -*- coding: utf-8 -*-
from odoo import fields, models


class SecureGuardDeviceReasonWizard(models.TransientModel):
    """Rejecting, suspending and revoking a computer always carry a written reason."""

    _name = 'secure.guard.device.reason.wizard'
    _description = 'Reject / Suspend / Revoke Computer'

    device_id = fields.Many2one('secure.guard.device', required=True, readonly=True)
    action = fields.Selection([('reject', 'Reject'), ('suspend', 'Suspend'),
                               ('revoke', 'Revoke')], required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        self.device_id._transition(self.action, self.reason)
        return {'type': 'ir.actions.act_window_close'}
