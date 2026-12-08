# -*- coding: utf-8 -*-
from odoo import _, fields, models

from odoo.addons.secure_guard_capture.models import capture_logic as cl


class SecureGuardCameraRequestWizard(models.TransientModel):
    """Owner asks for a camera session. The reason is shown to the employee, who decides."""

    _name = 'secure.guard.camera.request.wizard'
    _description = 'Request a camera session'

    device_id = fields.Many2one('secure.guard.device', required=True, readonly=True)
    employee_id = fields.Many2one('hr.employee', related='device_id.employee_id')
    reason = fields.Text(required=True,
                         help='Written to the employee exactly like this, and to the audit log.')
    seconds = fields.Integer(string='Time limit (seconds)', required=True, default=cl.CAMERA_DEFAULT_SECONDS)

    def action_request(self):
        self.ensure_one()
        session = self.env['secure.guard.camera.session']._request(self.device_id, self.reason, self.seconds)
        return {
            'type': 'ir.actions.act_window', 'res_model': 'secure.guard.camera.session',
            'res_id': session.id, 'view_mode': 'form', 'target': 'current',
        }
