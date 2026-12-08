# -*- coding: utf-8 -*-
from odoo import fields, models


class SecureGuardLicenseReasonWizard(models.TransientModel):
    """Suspension and revocation always carry a written reason (audit requirement)."""

    _name = 'secure.guard.license.reason.wizard'
    _description = 'Suspend / Revoke Licence'

    license_id = fields.Many2one('secure.guard.license', required=True, readonly=True)
    action = fields.Selection([('suspend', 'Suspend'), ('revoke', 'Revoke')], required=True,
                              readonly=True)
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        if self.action == 'suspend':
            self.license_id.action_suspend(reason=self.reason)
        else:
            self.license_id.action_revoke(reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}
