# -*- coding: utf-8 -*-
import json
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

RETENTION_DAYS = 365
ACTIONS = [
    ('export', 'Data exported'),
    ('employee_view', 'Employee activity opened'),
    ('device_action', 'Computer decision made from the dashboard'),
    ('session_revoke', 'Browser session revoked from the dashboard'),
]


class SecureGuardDashboardAudit(models.Model):
    """Who looked at an employee's records through the dashboard, who exported what, and which
    decisions were made from it. Rows are written by code only and cannot be edited or deleted
    through the ORM; the nightly job removes rows older than a year with SQL.

    Only the *fact* and the filters are stored, never the exported data itself."""

    _name = 'secure.guard.dashboard.audit'
    _description = 'Secure Guard Dashboard Access Audit'
    _order = 'id desc'

    at = fields.Datetime(string='Date', required=True, readonly=True, index=True)
    user_id = fields.Many2one('res.users', string='User', required=True, readonly=True,
                              ondelete='restrict', index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True,
                                 ondelete='restrict')
    action = fields.Selection(ACTIONS, required=True, readonly=True, index=True)
    summary = fields.Char(readonly=True)
    row_count = fields.Integer(string='Rows', readonly=True)
    filters = fields.Text(readonly=True, help='The filters that were active (JSON).')
    ip = fields.Char(string='IP address', readonly=True)

    def write(self, vals):
        raise AccessError(_('Audit entries are immutable.'))

    def unlink(self):
        raise AccessError(_('Audit entries cannot be deleted.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Audit entries are written by the system only.'))
        return super().create(vals_list)

    @api.model
    def _record(self, action, summary=None, rows=0, filters=None):
        """Append one entry for the current user (always called by the dashboard service)."""
        from odoo.http import request           # imported here: absent in cron / shell
        ip = False
        try:
            ip = request.httprequest.remote_addr if request else False
        except RuntimeError:
            ip = False
        return self.sudo().create({
            'at': fields.Datetime.now(), 'user_id': self.env.user.id,
            'company_id': self.env.company.id, 'action': action,
            'summary': (summary or '')[:200], 'row_count': rows,
            'filters': json.dumps(filters, sort_keys=True, default=str) if filters else False,
            'ip': (ip or '')[:64] or False,
        })

    @api.model
    def _cron_purge(self):
        cutoff = fields.Datetime.now() - timedelta(days=RETENTION_DAYS)
        self.env.cr.execute('DELETE FROM secure_guard_dashboard_audit WHERE at < %s', [cutoff])
