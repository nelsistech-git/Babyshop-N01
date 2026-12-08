# -*- coding: utf-8 -*-
import json

from odoo import _, fields, models
from odoo.exceptions import AccessError


class SecureGuardReassignment(models.Model):
    """Append-only record of every authorised reassignment (computer or licensed device)."""
    _name = 'secure.guard.reassignment'
    _description = 'Secure Guard Reassignment History'
    _order = 'at desc, id desc'

    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True)
    kind = fields.Selection([('device', 'Computer: office / employee'),
                             ('license', 'Licensed device: licence')], required=True, readonly=True)
    license_device_id = fields.Many2one('secure.guard.license.device', readonly=True,
                                        ondelete='set null', index=True)
    device_id = fields.Many2one('secure.guard.device', readonly=True, ondelete='set null')
    summary = fields.Char(readonly=True)
    details = fields.Text(readonly=True, help='JSON: before and after values.')
    reason = fields.Text(required=True, readonly=True)
    user_id = fields.Many2one('res.users', readonly=True, ondelete='set null')
    at = fields.Datetime(required=True, readonly=True, default=fields.Datetime.now, index=True)

    def write(self, vals):
        raise AccessError(_('Reassignment history is immutable.'))

    def unlink(self):
        raise AccessError(_('Reassignment history is immutable.'))

    def _record(self, kind, company, reason, summary, details, license_device=None, device=None):
        return self.sudo().create({
            'company_id': company.id, 'kind': kind, 'reason': reason, 'summary': summary,
            'license_device_id': license_device.id if license_device else False,
            'device_id': device.id if device else False, 'user_id': self.env.user.id,
            'details': json.dumps(details, sort_keys=True, default=str)})
