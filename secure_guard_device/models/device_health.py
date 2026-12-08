# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import AccessError


class SecureGuardDeviceHealth(models.Model):
    """One device-health sample. Deliberately narrow: numbers about the machine itself, nothing
    about what the employee is doing. The REST endpoint rejects any other field."""

    _name = 'secure.guard.device.health'
    _description = 'Secure Guard Device Health Sample'
    _order = 'collected_at desc, id desc'

    device_id = fields.Many2one('secure.guard.device', required=True, ondelete='cascade',
                                index=True, readonly=True)
    company_id = fields.Many2one('res.company', related='device_id.company_id', store=True,
                                 index=True)
    collected_at = fields.Datetime(required=True, index=True, readonly=True)
    received_at = fields.Datetime(readonly=True)
    delay_seconds = fields.Integer(readonly=True, help='Received minus collected: a large value '
                                   'means the agent was offline or its clock is wrong.')
    uptime_seconds = fields.Integer(readonly=True)
    disk_free_percent = fields.Float(readonly=True, digits=(5, 1))
    memory_used_percent = fields.Float(readonly=True, digits=(5, 1))
    cpu_load_percent = fields.Float(readonly=True, digits=(5, 1))
    pending_reboot = fields.Boolean(readonly=True)
    os_version = fields.Char(readonly=True)
    agent_version = fields.Char(readonly=True)

    _sql_constraints = [
        ('device_collected_uniq', 'unique(device_id, collected_at)',
         'This health sample was already received.'),
    ]

    def write(self, vals):
        if not self.env.su:
            raise AccessError(_('Health samples are written by the system only.'))
        return super().write(vals)

    def _cron_purge(self):
        """Delete samples older than each company's retention."""
        now = fields.Datetime.now()
        for company in self.env['res.company'].sudo().search([]):
            cutoff = now - timedelta(days=company.sg_health_retention_days)
            self.env.cr.execute(
                'DELETE FROM secure_guard_device_health h USING secure_guard_device d '
                'WHERE h.device_id = d.id AND d.company_id = %s AND h.collected_at < %s',
                [company.id, cutoff])
