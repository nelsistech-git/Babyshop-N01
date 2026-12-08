# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import monitor_logic


class ResCompany(models.Model):
    """Per-tenant monitoring settings. Defaults are conservative: every category is off until an
    owner turns it on for a computer, and nothing is collected before an employee notice exists."""

    _inherit = 'res.company'

    sg_mon_retention_days = fields.Integer(
        string='Keep monitoring data (days)', default=90,
        help='Activity events older than this are deleted every night. The same number is '
             'shown to employees in the monitoring notice.')
    sg_mon_require_ack = fields.Boolean(
        string='Employee must acknowledge the notice', default=True,
        help='When on, a computer starts reporting activity only after someone has read and '
             'acknowledged the current notice on that computer.')
    sg_mon_sample_seconds = fields.Integer(
        string='Sampling interval (seconds)', default=15,
        help='How often the agent looks at the foreground application. 5-300.')
    sg_mon_idle_threshold_seconds = fields.Integer(
        string='Idle after (seconds)', default=300,
        help='No keyboard or mouse input for this long counts as idle. Only the fact that there '
             'was input is used, never what was typed. 30-3600.')
    sg_mon_domain_exclude = fields.Text(
        string='Never report these websites',
        help='One domain per line, e.g. a bank, a health service or a webmail provider. A domain '
             'listed here (and its sub-domains) is dropped on the employee\'s computer and is '
             'refused by the server if it ever arrives.')

    @api.constrains('sg_mon_retention_days', 'sg_mon_sample_seconds',
                    'sg_mon_idle_threshold_seconds', 'sg_mon_domain_exclude')
    def _check_sg_mon(self):
        for c in self:
            if not 1 <= c.sg_mon_retention_days <= 3650:
                raise ValidationError(_('Monitoring retention must be between 1 and 3650 days.'))
            if not 5 <= c.sg_mon_sample_seconds <= 300:
                raise ValidationError(_('The sampling interval must be between 5 and 300 seconds.'))
            if not 30 <= c.sg_mon_idle_threshold_seconds <= 3600:
                raise ValidationError(_('The idle threshold must be between 30 and 3600 seconds.'))
            _good, bad = monitor_logic.parse_exclusion_text(c.sg_mon_domain_exclude)
            if bad:
                raise ValidationError(_('Not a valid domain name: %s', ', '.join(bad[:5])))

    def _sg_mon_exclusions(self):
        self.ensure_one()
        return monitor_logic.parse_exclusion_text(self.sg_mon_domain_exclude)[0]
