# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

LICENSE_TYPES = [
    ('trial', 'Trial'),
    ('monthly', 'Monthly'),
    ('annual', 'Annual'),
    ('enterprise', 'Custom Enterprise'),
]


class SecureGuardLicensePlan(models.Model):
    """Template of limits and duration used when generating licences."""

    _name = 'secure.guard.license.plan'
    _description = 'Secure Guard Licence Plan'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, copy=False, help='Stable technical identifier.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    license_type = fields.Selection(LICENSE_TYPES, required=True, default='annual')
    duration_days = fields.Integer(required=True, default=365,
                                   help='Length of the licence term counted from its start date.')
    max_devices = fields.Integer(string='Device limit', required=True, default=5,
                                 help='Distinct computers that may hold an active activation.')
    max_browser = fields.Integer(string='Browser installation limit', required=True, default=5)
    max_agent = fields.Integer(string='Agent installation limit', required=True, default=5)
    offline_grace_days = fields.Integer(
        required=True, default=7,
        help='Days after expiry during which an installed client keeps working offline.')
    company_id = fields.Many2one('res.company',
                                 help='Leave empty to make the plan available to every company.')
    description = fields.Text()
    license_count = fields.Integer(compute='_compute_license_count')

    _sql_constraints = [
        ('code_uniq', 'unique(code)', 'The plan code must be unique.'),
    ]

    @api.constrains('duration_days', 'max_devices', 'max_browser', 'max_agent',
                    'offline_grace_days')
    def _check_limits(self):
        for plan in self:
            if plan.duration_days < 1 or plan.duration_days > 3660:
                raise ValidationError(_('Duration must be between 1 and 3660 days.'))
            if min(plan.max_devices, plan.max_browser, plan.max_agent) < 0:
                raise ValidationError(_('Limits cannot be negative.'))
            if plan.max_devices < 1:
                raise ValidationError(_('A plan must allow at least one device.'))
            if not 0 <= plan.offline_grace_days <= 90:
                raise ValidationError(_('Offline grace must be between 0 and 90 days.'))

    def _compute_license_count(self):
        data = self.env['secure.guard.license']._read_group(
            [('plan_id', 'in', self.ids)], ['plan_id'], ['__count'])
        counts = {plan.id: count for plan, count in data}
        for plan in self:
            plan.license_count = counts.get(plan.id, 0)

    def _license_defaults(self):
        self.ensure_one()
        return {
            'license_type': self.license_type,
            'duration_days': self.duration_days,
            'max_devices': self.max_devices,
            'max_browser': self.max_browser,
            'max_agent': self.max_agent,
            'offline_grace_days': self.offline_grace_days,
        }
