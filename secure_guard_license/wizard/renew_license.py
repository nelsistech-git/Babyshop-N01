# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models

from ..models.license import utc_today


class SecureGuardLicenseRenewWizard(models.TransientModel):
    _name = 'secure.guard.license.renew.wizard'
    _description = 'Renew Licence'

    license_id = fields.Many2one('secure.guard.license', required=True, readonly=True)
    current_expiry = fields.Date(related='license_id.expires_on')
    extension_days = fields.Integer(string='Extend by (days)', required=True)
    new_expiry = fields.Date(compute='_compute_new_expiry')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        lic = self.env['secure.guard.license'].browse(res.get('license_id'))
        if lic and 'extension_days' in fields_list:
            res['extension_days'] = lic.duration_days
        return res

    @api.depends('license_id.expires_on', 'extension_days')
    def _compute_new_expiry(self):
        today = utc_today()
        for wiz in self:
            base = max(wiz.license_id.expires_on or today, today)
            wiz.new_expiry = base + timedelta(days=max(wiz.extension_days, 0))

    def action_renew(self):
        self.ensure_one()
        self.license_id.action_renew(days=self.extension_days)
        return {'type': 'ir.actions.act_window_close'}
