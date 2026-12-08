# -*- coding: utf-8 -*-
import calendar
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from . import multisite_logic as logic

_logger = logging.getLogger(__name__)
GAP_PARAM, TOUCH_PARAM, RETENTION_PARAM = (
    'secure_guard_multisite.gap_seconds', 'secure_guard_multisite.touch_seconds',
    'secure_guard_multisite.retention_days')


def _ts(dt):
    return calendar.timegm(dt.timetuple())


class SecureGuardConnection(models.Model):
    """One continuous stretch during which an installation connected from one public address.

    The public IP is ALWAYS the one this server observed on the authenticated request; a client
    cannot supply it. The agent may also report its local (LAN) addresses - kept only when they
    are private, and shown as 'reported by the device', never as proof of location.
    A new row starts when the address changes or after a silence longer than the gap.
    """
    _name = 'secure.guard.connection'
    _description = 'Secure Guard Network Connection'
    _order = 'last_seen_at desc, id desc'

    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True)
    product = fields.Selection([('browser', 'Secure Browser'), ('agent', 'Agent')], required=True,
                               readonly=True, index=True)
    license_device_id = fields.Many2one('secure.guard.license.device', string='Licensed device',
                                        required=True, index=True, readonly=True,
                                        ondelete='cascade')
    device_id = fields.Many2one('secure.guard.device', string='Computer', index=True,
                                readonly=True, ondelete='set null')
    device_name = fields.Char(readonly=True, help='Name when the connection started.')
    employee_id = fields.Many2one('hr.employee', readonly=True, ondelete='set null')
    office_id = fields.Many2one('secure.guard.office', readonly=True, index=True,
                                ondelete='set null', help='Office assigned when it started.')
    vpn_gateway_id = fields.Many2one('secure.guard.vpn.gateway', readonly=True, ondelete='set null')
    public_ip = fields.Char(string='Public IP (seen by server)', readonly=True, index=True)
    local_ips = fields.Char(string='Local IP (reported by device)', readonly=True)
    ip_change = fields.Selection([('first', 'First connection'), ('same', 'Same address as before'),
                                  ('changed', 'Address changed')], readonly=True, index=True)
    egress = fields.Selection([('na', 'Not applicable'), ('match', 'Through company gateway'),
                               ('mismatch', 'NOT through company gateway'),
                               ('unknown', 'Unknown')], readonly=True, index=True, default='na')
    started_at = fields.Datetime(readonly=True, required=True)
    last_seen_at = fields.Datetime(string='Last active', readonly=True, required=True, index=True)
    ended_at = fields.Datetime(readonly=True)
    state = fields.Selection([('open', 'Current'), ('ended', 'Ended')], default='open',
                             readonly=True, required=True, index=True)
    presence = fields.Selection([('online', 'Online'), ('offline', 'Offline')],
                                compute='_compute_presence', string='Network status')

    def init(self):
        # One open row per installation and product, even under concurrent heartbeats.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS sg_connection_one_open ON secure_guard_connection "
            "(license_device_id, product) WHERE state = 'open'")

    def _compute_presence(self):
        now = fields.Datetime.now()
        for rec in self:
            rec.presence = 'online' if rec.state == 'open' and rec.last_seen_at and \
                _ts(now) - _ts(rec.last_seen_at) <= 300 else 'offline'

    # ------------------------------------------------------------------ immutability
    def write(self, vals):
        if not self.env.su:
            raise AccessError(_('Connection history is written by the system only.'))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Connection history is written by the system only.'))
        return super().create(vals_list)

    def unlink(self):
        if not (self.env.su and self.env.context.get('sg_retention')):
            raise AccessError(_('Connection history is removed only by the retention job.'))
        return super().unlink()

    # ------------------------------------------------------------------ recording
    @api.model
    def _param_int(self, name, default):
        raw = self.env['ir.config_parameter'].sudo().get_param(name)
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            return default

    @api.model
    def _observe(self, license_device, product, ip, device=None, local_ips=None):
        """Fold one authenticated observation into the history (called by the service hooks).
        Cheap on the hot path: a heartbeat every 60 s writes at most once per 5 minutes."""
        ld = license_device.sudo()
        ip = (ip or '').strip()
        if not ld or not ip or product not in ('browser', 'agent'):
            return self.browse()
        Row = self.sudo()
        now = fields.Datetime.now().replace(microsecond=0)
        open_row = Row.search([('license_device_id', '=', ld.id), ('product', '=', product),
                               ('state', '=', 'open')], order='id desc', limit=1)
        decision = logic.observe_decision(
            {'ip': open_row.public_ip, 'last_seen_ts': _ts(open_row.last_seen_at)}
            if open_row else None, ip, _ts(now),
            gap_s=self._param_int(GAP_PARAM, 1800), touch_s=self._param_int(TOUCH_PARAM, 300))
        local = ', '.join(logic.sanitize_local_ips(local_ips)) or False
        if decision == 'skip':
            return open_row
        if decision == 'touch':
            vals = {'last_seen_at': now}
            if local and local != open_row.local_ips:
                vals['local_ips'] = local
            open_row.write(vals)
            return open_row
        prev_ip = open_row.public_ip
        if decision == 'rotate':
            open_row.write({'state': 'ended', 'ended_at': open_row.last_seen_at})
        if not prev_ip:
            last = Row.search([('license_device_id', '=', ld.id), ('product', '=', product)],
                              order='id desc', limit=1)
            prev_ip = last.public_ip
        device = device or self.env['secure.guard.device'].sudo().search(
            [('license_device_id', '=', ld.id)], limit=1)
        office = device.office_id
        gateway = office.vpn_gateway_ids.filtered(lambda g: g.state == 'active')[:1] if office \
            else self.env['secure.guard.vpn.gateway']
        egress = logic.egress_status(ip, office._egress_ranges_text() if office else '',
                                     office.egress_policy if office else 'none')
        row = Row.create({
            'company_id': ld.company_id.id, 'product': product, 'license_device_id': ld.id,
            'device_id': device.id or False, 'device_name': ld.name, 'employee_id':
            ld.employee_id.id or False, 'office_id': office.id or False,
            'vpn_gateway_id': gateway.id or False, 'public_ip': ip, 'local_ips': local,
            'ip_change': {'first': 'first', 'same': 'same', 'changed': 'changed'}.get(
                logic.classify_ip(prev_ip, ip), 'first'),
            'egress': egress, 'started_at': now, 'last_seen_at': now})
        if egress == 'mismatch':
            office.with_context(mail_post_autofollow=False).message_post(body=_(
                '%(dev)s connected from %(ip)s, which is not one of the static egress addresses '
                'of this office\'s gateway.', dev=ld.name, ip=ip))
        return row

    # ------------------------------------------------------------------ cron
    @api.model
    def _cron_housekeeping(self):
        """Close rows nobody has refreshed for longer than the gap; delete old ended rows."""
        now = fields.Datetime.now()
        gap = self._param_int(GAP_PARAM, 1800)
        stale = self.sudo().search([('state', '=', 'open'),
                                    ('last_seen_at', '<', now - timedelta(seconds=gap))])
        for row in stale:
            row.write({'state': 'ended', 'ended_at': row.last_seen_at})
        days = max(30, self._param_int(RETENTION_PARAM, 180))
        old = self.sudo().with_context(sg_retention=True).search(
            [('state', '=', 'ended'), ('ended_at', '<', now - timedelta(days=days))])
        count = len(old)
        old.unlink()
        if count:
            _logger.info('Secure Guard: removed %d connection records older than %d days',
                         count, days)
