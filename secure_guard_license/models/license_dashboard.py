# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models

from .license import utc_today

EXPIRING_DAYS = 30


class SecureGuardLicenseDashboard(models.TransientModel):
    """KPI page. Computed on open with the *user's* access rights (record rules apply)."""

    _name = 'secure.guard.license.dashboard'
    _description = 'Secure Guard Licence Dashboard'

    active_count = fields.Integer(compute='_compute_kpis')
    expired_count = fields.Integer(compute='_compute_kpis')
    suspended_count = fields.Integer(compute='_compute_kpis')
    revoked_count = fields.Integer(compute='_compute_kpis')
    draft_count = fields.Integer(compute='_compute_kpis', string='Not started')
    expiring_count = fields.Integer(compute='_compute_kpis', string='Expiring in 30 days')
    active_devices = fields.Integer(compute='_compute_kpis')
    active_browsers = fields.Integer(compute='_compute_kpis')
    active_agents = fields.Integer(compute='_compute_kpis')
    unassigned_devices = fields.Integer(compute='_compute_kpis')
    activations_7d = fields.Integer(compute='_compute_kpis', string='Activations (7 days)')
    denied_7d = fields.Integer(compute='_compute_kpis', string='Denied attempts (7 days)')

    def _expiring_domain(self):
        today = utc_today()
        return [('state', '=', 'active'), ('expires_on', '<=', today + timedelta(days=EXPIRING_DAYS))]

    def _compute_kpis(self):
        License = self.env['secure.guard.license']
        Activation = self.env['secure.guard.license.activation']
        Device = self.env['secure.guard.license.device']
        Log = self.env['secure.guard.license.log']
        week = fields.Datetime.now() - timedelta(days=7)
        values = {
            'active_count': License.search_count([('state', '=', 'active')]),
            'expired_count': License.search_count([('state', '=', 'expired')]),
            'suspended_count': License.search_count([('state', '=', 'suspended')]),
            'revoked_count': License.search_count([('state', '=', 'revoked')]),
            'draft_count': License.search_count([('state', '=', 'draft')]),
            'expiring_count': License.search_count(self._expiring_domain()),
            'active_devices': Device.search_count([('state', '=', 'active')]),
            'active_browsers': Activation.search_count([('state', '=', 'active'),
                                                        ('product', '=', 'browser')]),
            'active_agents': Activation.search_count([('state', '=', 'active'),
                                                      ('product', '=', 'agent')]),
            'unassigned_devices': Device.search_count([('state', '=', 'active'),
                                                       ('employee_id', '=', False)]),
            'activations_7d': Log.search_count([('event', 'in', ('device_activated',
                                                                 'device_reactivated')),
                                                ('at', '>=', week)]),
            'denied_7d': Log.search_count([('event', 'in', ('activation_denied', 'limit_reached',
                                                            'fingerprint_mismatch')),
                                           ('at', '>=', week)]),
        }
        for rec in self:
            rec.update(values)

    @api.model
    def action_open_dashboard(self):
        rec = self.create({})
        return {'type': 'ir.actions.act_window', 'name': _('Licence Dashboard'),
                'res_model': self._name, 'res_id': rec.id, 'view_mode': 'form',
                'target': 'main', 'context': {'form_view_initial_mode': 'readonly'}}

    # ---- drill-down buttons
    def _go(self, model, name, domain):
        return {'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
                'view_mode': 'tree,form', 'domain': domain}

    def _go_license(self, name, domain):
        return self._go('secure.guard.license', name, domain)

    def action_open_active(self):
        return self._go_license(_('Active Licences'), [('state', '=', 'active')])

    def action_open_expired(self):
        return self._go_license(_('Expired Licences'), [('state', '=', 'expired')])

    def action_open_suspended(self):
        return self._go_license(_('Suspended Licences'), [('state', '=', 'suspended')])

    def action_open_revoked(self):
        return self._go_license(_('Revoked Licences'), [('state', '=', 'revoked')])

    def action_open_draft(self):
        return self._go_license(_('Licences Not Started'), [('state', '=', 'draft')])

    def action_open_expiring(self):
        return self._go_license(_('Expiring Soon'), self._expiring_domain())

    def action_open_devices(self):
        return self._go('secure.guard.license.device', _('Active Devices'),
                        [('state', '=', 'active')])

    def action_open_unassigned(self):
        return self._go('secure.guard.license.device', _('Unassigned Devices'),
                        [('state', '=', 'active'), ('employee_id', '=', False)])

    def action_open_browsers(self):
        return self._go('secure.guard.license.activation', _('Browser Installations'),
                        [('state', '=', 'active'), ('product', '=', 'browser')])

    def action_open_agents(self):
        return self._go('secure.guard.license.activation', _('Agent Installations'),
                        [('state', '=', 'active'), ('product', '=', 'agent')])

    def action_open_denied(self):
        return self._go('secure.guard.license.log', _('Denied Attempts'),
                        [('event', 'in', ('activation_denied', 'limit_reached',
                                          'fingerprint_mismatch'))])
