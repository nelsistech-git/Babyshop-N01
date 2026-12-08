# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    """Per-tenant agent settings. Defaults are conservative."""

    _inherit = 'res.company'

    sg_agent_heartbeat_seconds = fields.Integer(
        string='Agent heartbeat (seconds)', default=60,
        help='How often an approved agent reports that it is alive. 30-3600.')
    sg_agent_offline_after_seconds = fields.Integer(
        string='Mark offline after (seconds)', default=300,
        help='A computer that has not connected for this long is shown as Offline.')
    sg_policy_validity_hours = fields.Integer(
        string='Policy validity (hours)', default=72,
        help='A signed policy stops being valid after this time. An agent that cannot refresh '
             'it stops collecting until it can.')
    sg_health_interval_seconds = fields.Integer(
        string='Health report interval (seconds)', default=300)
    sg_health_retention_days = fields.Integer(
        string='Keep health samples (days)', default=30,
        help='Older samples are deleted every night.')
    sg_device_require_assignment = fields.Boolean(
        string='Require employee and office before approval', default=True,
        help='A computer must have an accountable employee and an office before it can be '
             'approved, so that the monitoring notice has someone to be addressed to.')

    @api.constrains('sg_agent_heartbeat_seconds', 'sg_agent_offline_after_seconds',
                    'sg_policy_validity_hours', 'sg_health_interval_seconds',
                    'sg_health_retention_days')
    def _check_sg_agent_settings(self):
        for c in self:
            if not 30 <= c.sg_agent_heartbeat_seconds <= 3600:
                raise ValidationError(_('Agent heartbeat must be between 30 and 3600 seconds.'))
            if c.sg_agent_offline_after_seconds < 2 * c.sg_agent_heartbeat_seconds:
                raise ValidationError(_(
                    'Offline threshold must be at least twice the heartbeat, otherwise healthy '
                    'computers would flicker to Offline.'))
            if not 1 <= c.sg_policy_validity_hours <= 720:
                raise ValidationError(_('Policy validity must be between 1 and 720 hours.'))
            if not 30 <= c.sg_health_interval_seconds <= 86400:
                raise ValidationError(_('Health interval must be between 30 seconds and 1 day.'))
            if not 1 <= c.sg_health_retention_days <= 365:
                raise ValidationError(_('Health retention must be between 1 and 365 days.'))
