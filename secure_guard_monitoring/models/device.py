# -*- coding: utf-8 -*-
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.secure_guard_device.models import device_logic

from . import monitor_logic

# toggle field -> policy category. Health is always on for an approved computer (Phase 06).
TOGGLES = {
    'mon_session': 'session', 'mon_app_usage': 'app_usage', 'mon_domain': 'domain',
    'mon_activity': 'activity', 'mon_usb': 'usb', 'mon_network': 'network', 'mon_alert': 'alert',
}
ACK_FIELDS = {'mon_notice_acked_version', 'mon_notice_acked_on', 'mon_notice_acked_by',
              'mon_last_event_at'}


class SecureGuardDevice(models.Model):
    _inherit = 'secure.guard.device'

    mon_session = fields.Boolean(string='Login / logout and restarts', tracking=True)
    mon_app_usage = fields.Boolean(string='Application usage', tracking=True)
    mon_domain = fields.Boolean(string='Website domains', tracking=True)
    mon_activity = fields.Boolean(string='Active / idle time', tracking=True)
    mon_usb = fields.Boolean(string='USB devices', tracking=True)
    mon_network = fields.Boolean(string='Network connection', tracking=True)
    mon_alert = fields.Boolean(string='Security alerts', tracking=True)
    mon_notice_acked_version = fields.Integer(string='Notice acknowledged (version)', readonly=True)
    mon_notice_acked_on = fields.Datetime(readonly=True)
    mon_notice_acked_by = fields.Char(string='Acknowledged by account', readonly=True)
    mon_last_event_at = fields.Datetime(string='Last activity event received', readonly=True)
    mon_collecting = fields.Char(string='Reporting now', compute='_compute_mon_collecting')

    # ------------------------------------------------------------------ rules
    def _mon_toggles(self):
        self.ensure_one()
        t = {'health': True}
        t.update({cat: bool(self[f]) for f, cat in TOGGLES.items()})
        return t

    def _mon_notice_ok(self):
        self.ensure_one()
        return bool(self.env['secure.guard.monitor.notice']._current(self.company_id))

    def _mon_ack_ok(self):
        """The employee has been told (and, if the company requires it, has acknowledged)."""
        self.ensure_one()
        company = self.company_id.sudo()
        notice = self.env['secure.guard.monitor.notice']._current(company)
        return monitor_logic.notice_gate(company.sg_mon_require_ack, notice.version,
                                         self.mon_notice_acked_version)

    def _mon_options(self):
        company = self.company_id.sudo()
        return {
            'app_usage': {'interval_seconds': company.sg_mon_sample_seconds},
            'activity': {'interval_seconds': company.sg_mon_sample_seconds,
                         'idle_threshold_seconds': company.sg_mon_idle_threshold_seconds},
            'domain': {'exclude': company._sg_mon_exclusions()},
        }

    def _monitor_enabled_options(self):
        """{category: options} the computer may report RIGHT NOW (server-side authorisation)."""
        self.ensure_one()
        enabled = monitor_logic.enabled_categories(
            self._mon_toggles(), self.state, self._mon_notice_ok())
        options = self._mon_options()
        out = {c: options.get(c) or {} for c in enabled if c != 'health'}
        if not self._mon_ack_ok():
            out = {}
        return out

    @api.depends('mon_session', 'mon_app_usage', 'mon_domain', 'mon_activity', 'mon_usb',
                 'mon_network', 'mon_alert', 'state', 'mon_notice_acked_version')
    def _compute_mon_collecting(self):
        labels = monitor_logic.CATEGORY_LABELS
        for rec in self:
            if rec.state != 'approved':
                rec.mon_collecting = _('Nothing (computer is not approved)')
                continue
            cats = [labels['health']] + [labels[c] for c in sorted(rec._monitor_enabled_options())]
            rec.mon_collecting = ', '.join(cats)

    # ------------------------------------------------------------------ policy
    def _policy_body(self, activation, now):
        self.ensure_one()
        company = self.company_id.sudo()
        notice = self.env['secure.guard.monitor.notice']._current(company)
        enabled = ['health'] + list(monitor_logic.enabled_categories(
            self._mon_toggles(), 'approved', bool(notice)))
        return device_logic.build_policy_body(
            tenant=company.sg_tenant_slug, device_id=activation.install_id,
            version=max(self.policy_version, 1), now=now,
            validity_hours=company.sg_policy_validity_hours,
            heartbeat_seconds=company.sg_agent_heartbeat_seconds,
            health_interval_seconds=company.sg_health_interval_seconds,
            enabled_categories=tuple(sorted(set(enabled))), category_options=self._mon_options(),
            notice_version=notice.version or None,
            notice_ack_required=company.sg_mon_require_ack,
            retention_days=company.sg_mon_retention_days)

    # ------------------------------------------------------------------ guarded writes
    def write(self, vals):
        toggled = set(TOGGLES) & set(vals)
        if not self.env.su:
            if ACK_FIELDS & set(vals):
                raise AccessError(_('This field is managed by the system.'))
            if toggled:
                # Enabling collection is an owner decision; a manager can only reduce it.
                grants = any(vals[f] and not rec[f] for f in toggled for rec in self)
                self._require_level('owner' if grants else 'manager')
        before = {r.id: {f: r[f] for f in toggled} for r in self} if toggled else {}
        res = super().write(vals)
        for rec in self if toggled else ():
            changed = {f: rec[f] for f in toggled if rec[f] != before[rec.id][f]}
            if changed:
                self.env['secure.guard.device.log'].record(
                    rec, 'monitoring_changed', actor_type='user', actor_user=self.env.user,
                    note=', '.join('%s: %s' % (rec._fields[f].string, _('on') if v else _('off'))
                                   for f, v in sorted(changed.items())),
                    details={'changed': {TOGGLES[f]: v for f, v in changed.items()}})
        return res

    def action_mon_disable_all(self):
        """Manager-level panic button: stop every activity category at once."""
        self._require_level('manager')
        self.write({f: False for f in TOGGLES})
        return True
