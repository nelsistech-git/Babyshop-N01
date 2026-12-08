# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import AccessError

from . import multisite_logic as logic


class SecureGuardDevice(models.Model):
    _inherit = 'secure.guard.device'

    connection_ids = fields.One2many('secure.guard.connection', 'device_id', readonly=True)
    connection_count = fields.Integer(compute='_compute_connection_count')

    def _compute_connection_count(self):
        for rec in self:
            rec.connection_count = self.env['secure.guard.connection'].search_count(
                [('device_id', '=', rec.id)])

    def action_open_reassign_wizard(self):
        self.ensure_one()
        self._require_level('manager')
        wiz = self.env['secure.guard.device.reassign.wizard'].create({
            'device_id': self.id, 'office_id': self.office_id.id, 'employee_id': self.employee_id.id})
        return {'type': 'ir.actions.act_window', 'res_model': wiz._name, 'res_id': wiz.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Reassign computer')}

    def action_open_license_reassign_wizard(self):
        self.ensure_one()
        if not self.env.user.has_group('secure_guard_device.group_device_owner'):
            raise AccessError(_('Only device owners can move a device to another licence.'))
        wiz = self.env['secure.guard.license.reassign.wizard'].create(
            {'license_device_id': self.license_device_id.id})
        return {'type': 'ir.actions.act_window', 'res_model': wiz._name, 'res_id': wiz.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Move to another licence')}

    def action_open_connections(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Connections: %s', self.name),
                'res_model': 'secure.guard.connection', 'view_mode': 'tree,form',
                'domain': [('device_id', '=', self.id)]}

    # ------------------------------------------------------------------ connection diagnostics
    def connection_diagnostics(self):
        """Why does this computer look the way it does? Read-only; no secrets."""
        self.ensure_one()
        checks = []

        def add(cid, label, status, detail):
            checks.append({'id': cid, 'label': label, 'status': status, 'detail': detail})

        now = fields.Datetime.now()
        if not self.last_connection:
            add('seen', _('Last connection'), 'fail', _('This computer has never connected.'))
        else:
            hours = (now - self.last_connection).total_seconds() / 3600
            add('seen', _('Last connection'),
                'ok' if hours < 0.25 else 'warn' if hours < 24 else 'fail',
                _('%(when)s (%(h).1f hours ago).', when=fields.Datetime.to_string(self.last_connection),
                  h=hours))
        ip = self.public_ip
        add('ip', _('Public IP seen by this server'), 'ok' if ip else 'warn', ip or _('None recorded.'))
        office = self.office_id
        if not office:
            add('office', _('Office'), 'info', _('No office assigned.%s', (
                _(' The address matches "%s".', self.suggested_office_id.name)
                if self.suggested_office_id else '')))
        elif not office.public_ip_ranges:
            add('office', _('Office'), 'info', _('%s has no address ranges, so the address cannot be compared.',
                                                office.name))
        else:
            match = self.env['secure.guard.office'].suggest_for_ip(self.company_id, ip)
            if match == office:
                add('office', _('Office'), 'ok', _('The address belongs to %s.', office.name))
            elif match:
                add('office', _('Office'), 'warn', _(
                    'Assigned to %(a)s, but the address matches %(b)s. The computer may have moved '
                    'or be working remotely.', a=office.name, b=match.name))
            else:
                add('office', _('Office'), 'warn', _(
                    'Assigned to %s, but the address is outside its ranges (remote work, mobile '
                    'network or a changed office address).', office.name))
        last = self.env['secure.guard.connection'].sudo().search(
            [('device_id', '=', self.id), ('product', '=', 'agent')], limit=1)
        if office and office.egress_policy == 'expected':
            st = last.egress or 'unknown'
            add('egress', _('Company gateway'), {'match': 'ok', 'na': 'info'}.get(st, 'warn'), {
                'match': _('Traffic leaves through the company gateway.'),
                'mismatch': _('The address is NOT one of the gateway\'s static egress addresses '
                              '(VPN off or split tunnelling).'),
                'unknown': _('Cannot be compared yet.'), 'na': _('No active gateway is configured.'),
            }[st])
        week = self.env['secure.guard.connection'].sudo().search_count(
            [('device_id', '=', self.id), ('ip_change', '=', 'changed'),
             ('started_at', '>=', now - timedelta(days=7))])
        add('changes', _('Address changes (7 days)'), 'warn' if week > 5 else 'ok',
            _('%d change(s).', week) + (_(' Frequent changes are normal for a laptop on varying networks.')
                                        if week > 5 else ''))
        if last.local_ips:
            add('local', _('Local address (reported by the device)'), 'info', last.local_ips)
        lic = self.license_device_id.sudo().license_id
        add('license', _('Licence'), 'ok' if lic.state == 'active' else 'fail',
            _('%(n)s is %(s)s.', n=lic.display_name, s=lic.state))
        return checks
