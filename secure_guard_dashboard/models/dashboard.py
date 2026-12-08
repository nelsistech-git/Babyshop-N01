# -*- coding: utf-8 -*-
"""Data service of the owner dashboard.

Security model (read this before changing anything):

* Every query runs with the CALLER's rights. There is no ``sudo()`` on a model that holds
  monitoring data, so tenant isolation (company record rules, Phase 03-08) and employee /
  department scoping (``secure_guard_reports`` rules) apply to every number, list and export the
  dashboard returns. A Team Lead gets his or her own department's rows because the database
  query is restricted, not because the page hides them.
* ``sudo()`` is used for one thing only: reading the *display name* of a record (employee,
  department, office, user) whose id was already returned by a rights-checked query.
* Sections the caller may not read are not computed at all (``caps``); the interface hides them.
* Owner actions are delegated to the existing model methods, which re-check the role. The
  dashboard never writes a record itself.
* Opening an employee's detail, every export, every owner action and every session revocation
  is written to an append-only audit log.
"""
import csv
import io
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.secure_guard_device.models import device_logic

from . import dashboard_logic as dl

M_DEVICE = 'secure.guard.device'
M_DEVLOG = 'secure.guard.device.log'
M_APP = 'secure.guard.monitor.app.usage'
M_DOMAIN = 'secure.guard.monitor.domain.visit'
M_ACTIVITY = 'secure.guard.monitor.activity'
M_EVENT = 'secure.guard.monitor.event'
M_LICENSE = 'secure.guard.license'
M_LICLOG = 'secure.guard.license.log'
M_SESSION = 'secure.guard.browser.session'
M_ALERT = 'secure.guard.browser.alert'
M_LOGIN = 'secure.guard.browser.login.log'
M_SHOT = 'secure.guard.screenshot'
M_CAMERA = 'secure.guard.camera.session'
M_CAPAUDIT = 'secure.guard.capture.audit'
M_AUDIT = 'secure.guard.dashboard.audit'

G_OWNER = 'secure_guard_device.group_device_owner'
G_MANAGER = 'secure_guard_device.group_device_manager'
G_VIEWER = 'secure_guard_device.group_device_viewer'
G_TEAM = 'secure_guard_reports.group_report_team'
G_BROWSER_MANAGER = 'secure_guard_browser.group_browser_manager'
G_LICENSE_MANAGER = 'secure_guard_license.group_license_manager'

# Every (model, field) this file reads, searches or groups by. ``tools/validate_phase09.py``
# checks each one against the model definitions of all phases, because the Odoo code cannot be
# executed where this phase was built.
USED_FIELDS = {
    M_DEVICE: ['code', 'name', 'os', 'employee_id', 'department_id', 'office_id', 'public_ip',
               'last_connection', 'registered_at', 'presence', 'state', 'display_status',
               'agent_version', 'mon_last_event_at', 'last_health_at', 'last_disk_free_percent',
               'last_memory_used_percent', 'last_cpu_load_percent', 'last_pending_reboot',
               'license_device_id', 'company_id'],
    M_DEVLOG: ['device_id', 'event', 'at', 'actor_type', 'actor_user_id', 'note'],
    M_APP: ['employee_id', 'department_id', 'office_id', 'device_id', 'occurred_at', 'app_name',
            'process_name', 'duration_seconds', 'is_browser'],
    M_DOMAIN: ['employee_id', 'department_id', 'office_id', 'device_id', 'occurred_at', 'domain',
               'visit_count', 'browser'],
    M_ACTIVITY: ['employee_id', 'department_id', 'office_id', 'device_id', 'occurred_at', 'state',
                 'duration_seconds'],
    M_EVENT: ['employee_id', 'department_id', 'office_id', 'device_id', 'occurred_at', 'category',
              'kind', 'severity', 'summary'],
    M_LICENSE: ['name', 'label', 'state', 'license_type', 'expires_on', 'days_remaining'],
    M_LICLOG: ['license_id', 'event', 'at', 'actor_type', 'actor_user_id', 'note'],
    M_SESSION: ['name', 'user_id', 'employee_id', 'device_id', 'state', 'expires_at', 'last_seen_at',
                'idle_expires_at', 'public_ip', 'issued_at'],
    M_ALERT: ['name', 'kind', 'severity', 'state', 'count', 'last_at', 'device_id', 'user_id'],
    M_LOGIN: ['at', 'event', 'outcome', 'device_id', 'user_id', 'ip', 'actor_user_id', 'reason'],
    M_SHOT: ['employee_id', 'department_id', 'office_id', 'device_id', 'captured_at', 'width',
             'height', 'size_bytes', 'expires_at', 'view_count'],
    M_CAMERA: ['employee_id', 'device_id', 'state', 'requested_at', 'requested_by_name',
               'duration_seconds', 'reason'],
    M_CAPAUDIT: ['device_id', 'event', 'at', 'actor_type', 'actor_name', 'note'],
    M_AUDIT: ['at', 'user_id', 'company_id', 'action', 'summary', 'row_count', 'filters', 'ip'],
    'secure.guard.office': ['name'],
    'hr.employee': ['name', 'department_id', 'user_id'],
}

ADMIN_FEED = 12
LIST_LIMIT = 15
TOP = 8
DEVICE_OPTION_LIMIT = 500
EMPLOYEE_ROWS = 50
DETAIL_ROWS = 40

DEVICE_ACTION_METHOD = {'approve': 'action_approve', 'resume': 'action_resume',
                        'reinstate': 'action_reinstate'}
NEEDS_REASON = ('reject', 'suspend', 'revoke')


class SecureGuardDashboard(models.AbstractModel):
    _name = 'secure.guard.dashboard'
    _description = 'Secure Guard Owner Dashboard (data service)'

    # ================================================================== plumbing
    def _today(self):
        return fields.Date.context_today(self)

    def _tz(self):
        return self.env.context.get('tz') or self.env.user.tz or 'UTC'

    def _filters(self, raw):
        return dl.normalize_filters(raw, self._today())

    def _bounds(self, f, first=None, last=None):
        return dl.utc_bounds(first or fields.Date.from_string(f['date_from']),
                             last or fields.Date.from_string(f['date_to']), self._tz())

    def _readable(self, model):
        return self.env[model].check_access_rights('read', raise_exception=False)

    def _require_read(self, model):
        self.env[model].check_access_rights('read')

    def _dt(self, value):
        return fields.Datetime.to_string(value) if value else False

    @staticmethod
    def _m2o(value, empty=None):
        """read_group returns (id, name) for a many2one group, or False."""
        if value:
            return value[0], value[1]
        return False, empty or _('Not assigned')

    def _name_of(self, record):
        """Display name of a record whose id came from a rights-checked query."""
        return record.sudo().display_name if record else ''

    def _selection_label(self, record, field):
        value = record[field]
        return dict(record._fields[field]._description_selection(self.env)).get(value, value or '')

    def _caps(self):
        user = self.env.user
        has = user.has_group
        can = self._readable
        scope = 'company' if has(G_VIEWER) else ('team' if has(G_TEAM) else 'self')
        return {
            'scope': scope,
            'devices': can(M_DEVICE), 'licenses': can(M_LICENSE), 'sessions': can(M_SESSION),
            'alerts': can(M_ALERT), 'app': can(M_APP), 'domain': can(M_DOMAIN),
            'activity': can(M_ACTIVITY), 'events': can(M_EVENT),
            'screenshots': can(M_SHOT), 'camera': can(M_CAMERA), 'device_log': can(M_DEVLOG),
            'license_log': can(M_LICLOG), 'login_log': can(M_LOGIN), 'capture_audit': can(M_CAPAUDIT),
            'audit': can(M_AUDIT),
            'is_owner': has(G_OWNER), 'is_manager': has(G_MANAGER),
            'sessions_manage': has(G_BROWSER_MANAGER), 'licenses_manage': has(G_LICENSE_MANAGER),
        }

    # ================================================================== domains
    def _scope_terms(self, f):
        """The employee / department / office / device filters as (field, value) pairs."""
        return [(k, f[k]) for k in ('employee_id', 'department_id', 'office_id') if f[k]]

    def _device_domain(self, f):
        dom = [(k, '=', v) for k, v in self._scope_terms(f)]
        if f['device_id']:
            dom.append(('id', '=', f['device_id']))
        return dom

    def _mon_domain(self, f, bounds, time_field='occurred_at'):
        dom = [(time_field, '>=', bounds[0]), (time_field, '<', bounds[1])]
        dom += [(k, '=', v) for k, v in self._scope_terms(f)]
        if f['device_id']:
            dom.append(('device_id', '=', f['device_id']))
        return dom

    def _app_domain(self, f, bounds):
        dom = self._mon_domain(f, bounds)
        if f['app']:
            dom += ['|', ('app_name', 'ilike', f['app']), ('process_name', 'ilike', f['app'])]
        return dom

    def _licence_device_ids(self, f):
        """Browser sessions and alerts belong to licensed devices; resolve the filters through
        the computers the caller may see. None = no filter."""
        if not (self._scope_terms(f) or f['device_id']):
            return None
        return self.env[M_DEVICE].search(self._device_domain(f)).mapped('license_device_id').ids

    def _session_domain(self, f):
        dom = [('state', '=', 'active'), ('expires_at', '>', fields.Datetime.now())]
        ids = self._licence_device_ids(f)
        if ids is not None:
            dom.append(('device_id', 'in', ids))
        return dom

    def _alert_domain(self, f):
        dom = [('state', 'in', ('new', 'acknowledged'))]
        ids = self._licence_device_ids(f)
        if ids is not None:
            dom.append(('device_id', 'in', ids))
        return dom

    def _device_alert_domain(self, f, bounds):
        return self._mon_domain(f, bounds) + [('category', '=', 'alert'),
                                              ('severity', 'in', ('warning', 'critical'))]

    def _expiring_domain(self):
        today = self._today()
        return [('state', '=', 'active'), ('expires_on', '>=', today),
                ('expires_on', '<=', today + timedelta(days=dl.EXPIRING_DAYS))]

    def _health_domains(self, f):
        base = self._device_domain(f) + [('state', '=', 'approved')]
        have = base + [('last_health_at', '!=', False)]
        return {
            'disk_low': have + [('last_disk_free_percent', '<', dl.DISK_FREE_LOW)],
            'memory_high': have + [('last_memory_used_percent', '>', dl.MEMORY_USED_HIGH)],
            'cpu_high': have + [('last_cpu_load_percent', '>', dl.CPU_LOAD_HIGH)],
            'reboot_pending': have + [('last_pending_reboot', '=', True)],
            'no_data': base + [('last_health_at', '=', False)],
        }

    # ================================================================== options
    @api.model
    def get_options(self):
        """Choices for the filter bar: only people and places the caller may already see."""
        caps = self._caps()
        out = {'caps': caps, 'employees': [], 'departments': [], 'offices': [], 'devices': [],
               'presets': ['today', 'yesterday', '7d', '30d', 'month', 'custom'],
               'categories': list(dl.CATEGORIES), 'max_days': dl.MAX_RANGE_DAYS}
        if not caps['devices']:
            return out
        devices = self.env[M_DEVICE].search([], limit=DEVICE_OPTION_LIMIT, order='name')
        out['devices'] = [{'id': d.id, 'name': '%s (%s)' % (d.name, d.code or '-')} for d in devices]
        out['employees'] = sorted(
            ({'id': e.id, 'name': e.sudo().name} for e in devices.mapped('employee_id')),
            key=lambda r: r['name'].lower())
        out['departments'] = sorted(
            ({'id': d.id, 'name': d.sudo().display_name} for d in devices.mapped('department_id')),
            key=lambda r: r['name'].lower())
        offices = devices.mapped('office_id')
        if caps['scope'] == 'company':
            offices |= self.env['secure.guard.office'].search([])
        out['offices'] = sorted(({'id': o.id, 'name': o.sudo().name} for o in offices),
                                key=lambda r: r['name'].lower())
        return out

    # ================================================================== summary (cards)
    def _status_counts(self, f):
        groups = self.env[M_DEVICE].read_group(
            self._device_domain(f), ['display_status'], ['display_status'], lazy=False)
        counts = {g['display_status']: g['__count'] for g in groups}
        return {k: counts.get(k, 0) for k in
                ('approved', 'offline', 'pending', 'suspended', 'revoked')}

    @api.model
    def get_summary(self, filters=None):
        f = self._filters(filters)
        caps = self._caps()
        bounds = self._bounds(f)
        cards, status = [], []
        if caps['devices']:
            counts = self._status_counts(f)
            total = sum(counts.values())
            approved = counts['approved'] + counts['offline']
            cards += [
                self._card('total', _('Total Computers'), total, 'fa-desktop',
                           _('%s revoked', counts['revoked']), 'devices_all'),
                self._card('online', _('Online Computers'), counts['approved'], 'fa-signal',
                           _('%s%% of approved', int(dl.pct(counts['approved'], approved, 0))),
                           'devices_online'),
                self._card('offline', _('Offline Computers'), counts['offline'], 'fa-plug',
                           _('Approved, not connected'), 'devices_offline'),
                self._card('pending', _('Pending Approvals'), counts['pending'], 'fa-hourglass-half',
                           _('Waiting for an owner'), 'devices_pending'),
            ]
            status = [
                {'key': 'online', 'label': _('Online'), 'value': counts['approved']},
                {'key': 'offline', 'label': _('Offline'), 'value': counts['offline']},
                {'key': 'pending', 'label': _('Pending'), 'value': counts['pending']},
                {'key': 'suspended', 'label': _('Suspended'), 'value': counts['suspended']},
                {'key': 'revoked', 'label': _('Revoked'), 'value': counts['revoked']},
            ]
        if caps['licenses']:
            License = self.env[M_LICENSE]
            cards += [
                self._card('licenses', _('Active Licenses'),
                           License.search_count([('state', '=', 'active')]), 'fa-key',
                           _('%s expiring in %s days',
                             License.search_count(self._expiring_domain()), dl.EXPIRING_DAYS),
                           'licenses_active'),
                self._card('expired', _('Expired Licenses'),
                           License.search_count([('state', '=', 'expired')]), 'fa-calendar-times-o',
                           _('Renew to restore access'), 'licenses_expired'),
            ]
        if caps['sessions']:
            cards.append(self._card(
                'sessions', _('Browser Sessions'),
                self.env[M_SESSION].search_count(self._session_domain(f)), 'fa-globe',
                _('Signed in right now'), 'sessions'))
        if caps['alerts']:
            open_alerts = self.env[M_ALERT].search_count(self._alert_domain(f))
            device_alerts = (self.env[M_EVENT].search_count(self._device_alert_domain(f, bounds))
                             if caps['events'] else 0)
            cards.append(self._card(
                'alerts', _('Security Alerts'), open_alerts, 'fa-shield',
                _('%s device alerts in range', device_alerts), 'alerts'))
        return {
            'caps': caps, 'filters': f, 'cards': cards, 'status': status,
            'by_office': self._breakdown('office_id', f, bounds, caps) if caps['devices'] else [],
            'by_department': (self._breakdown('department_id', f, bounds, caps)
                              if caps['devices'] else []),
            'health': self._health(f) if caps['devices'] else [],
            'licenses': self._expiring_list() if caps['licenses'] else [],
        }

    @staticmethod
    def _card(key, label, value, icon, sub, drill):
        return {'key': key, 'label': label, 'value': value, 'icon': icon, 'sub': sub,
                'drill': drill, 'tone': dl.card_tone(key, value)}

    def _breakdown(self, field, f, bounds, caps):
        """Computers (and, where the caller may read it, active/idle time) per office or
        department."""
        rows = {}
        groups = self.env[M_DEVICE].read_group(
            self._device_domain(f), [field], [field, 'display_status'], lazy=False)
        for g in groups:
            gid, label = self._m2o(g[field])
            row = rows.setdefault(gid, {'id': gid, 'label': label, 'devices': 0, 'online': 0,
                                        'active_seconds': 0, 'idle_seconds': 0})
            row['devices'] += g['__count']
            if g['display_status'] == 'approved':
                row['online'] += g['__count']
        if caps['activity']:
            groups = self.env[M_ACTIVITY].read_group(
                self._mon_domain(f, bounds), ['duration_seconds:sum'], [field, 'state'], lazy=False)
            for g in groups:
                gid, label = self._m2o(g[field])
                row = rows.setdefault(gid, {'id': gid, 'label': label, 'devices': 0, 'online': 0,
                                            'active_seconds': 0, 'idle_seconds': 0})
                key = 'active_seconds' if g['state'] == 'active' else 'idle_seconds'
                row[key] += g['duration_seconds'] or 0
        out = sorted(rows.values(), key=lambda r: (-r['devices'], -r['active_seconds']))[:12]
        for row in out:
            row['active_label'] = dl.fmt_duration(row['active_seconds'])
        return out

    def _health(self, f):
        Device = self.env[M_DEVICE]
        labels = {'disk_low': _('Low disk space'), 'memory_high': _('High memory use'),
                  'cpu_high': _('High CPU load'), 'reboot_pending': _('Restart pending'),
                  'no_data': _('No health report yet')}
        return [{'key': key, 'label': labels[key], 'value': Device.search_count(dom),
                 'drill': 'health_' + key} for key, dom in self._health_domains(f).items()]

    def _expiring_list(self):
        rows = self.env[M_LICENSE].search(self._expiring_domain(), order='expires_on asc', limit=5)
        return [{'id': r.id, 'name': r.name, 'label': r.label or '',
                 'type': self._selection_label(r, 'license_type'),
                 'expires_on': fields.Date.to_string(r.expires_on),
                 'days_remaining': r.days_remaining} for r in rows]

    # ================================================================== computers table
    @api.model
    def get_devices(self, filters=None, table=None):
        f = self._filters(filters)
        t = dl.normalize_table(table)
        caps = self._caps()
        if not caps['devices']:
            return {'denied': True, 'rows': [], 'total': 0}
        Device = self.env[M_DEVICE]
        dom = self._device_domain(f)
        if t['status']:
            dom.append(('display_status', '=', t['status']))
        if t['q']:
            dom += self._search_terms(t['q'])
        total = Device.search_count(dom)
        order = '%s %s nulls last, id desc' % (dl.DEVICE_SORTS[t['sort']],
                                               'desc' if t['desc'] else 'asc')
        offset = (t['page'] - 1) * t['page_size']
        records = Device.search(dom, order=order, limit=t['page_size'], offset=offset)
        rows = [self._device_row(rec, caps) for rec in records]
        return {'rows': rows, 'total': total, 'page': t['page'], 'page_size': t['page_size'],
                'pages': max(1, -(-total // t['page_size'])), 'table': t}

    def _search_terms(self, q):
        # Employee names are matched with sudo to get ids only; the device search that uses
        # them is still limited to the caller's rows.
        employees = self.env['hr.employee'].sudo().search([('name', 'ilike', q)], limit=200).ids
        return ['|', '|', '|', ('name', 'ilike', q), ('code', 'ilike', q),
                ('public_ip', 'ilike', q), ('employee_id', 'in', employees)]

    def _device_row(self, rec, caps):
        key, label = dl.classify_agent(rec.state, rec.presence, rec.last_connection)
        return {
            'id': rec.id, 'code': rec.code or '', 'name': rec.name,
            'employee': self._name_of(rec.employee_id), 'employee_id': rec.employee_id.id or False,
            'department': self._name_of(rec.department_id),
            'office': self._name_of(rec.office_id),
            'os': rec.os or '', 'public_ip': rec.public_ip or '',
            'last_active': self._dt(rec.last_connection),
            'last_event': self._dt(rec.mon_last_event_at),
            'agent_key': key, 'agent_label': label, 'agent_version': rec.agent_version or '',
            'state': rec.state, 'state_label': dict(device_logic.STATES).get(rec.state, rec.state),
            'actions': dl.available_actions(rec.state, caps['is_owner'], caps['is_manager'],
                                            device_logic.TRANSITIONS, device_logic.REASON_REQUIRED),
        }

    # ================================================================== employee activity
    def _activity_block(self, f, caps, bounds):
        """Time, applications and websites for the current filters."""
        want = lambda cat: f['category'] in (None, cat)             # noqa: E731
        out = {'active_seconds': 0, 'idle_seconds': 0, 'buckets': [], 'apps': [], 'domains': [],
               'events': [], 'app_seconds': 0}
        if caps['activity'] and want('activity'):
            Activity = self.env[M_ACTIVITY]
            for g in Activity.read_group(self._mon_domain(f, bounds), ['duration_seconds:sum'],
                                         ['state'], lazy=False):
                out['active_seconds' if g['state'] == 'active' else 'idle_seconds'] += (
                    g['duration_seconds'] or 0)
            first, last = fields.Date.from_string(f['date_from']), fields.Date.from_string(f['date_to'])
            for b in dl.make_buckets(first, last):
                seconds = {'active': 0, 'idle': 0}
                bdom = self._mon_domain(f, self._bounds(f, b['from'], b['to']))
                for g in Activity.read_group(bdom, ['duration_seconds:sum'], ['state'], lazy=False):
                    seconds[g['state']] = g['duration_seconds'] or 0
                out['buckets'].append({'label': b['label'], 'active': seconds['active'],
                                       'idle': seconds['idle']})
        if caps['app'] and want('app_usage'):
            rows = [{'label': g['app_name'] or _('(unknown)'), 'value': g['duration_seconds'] or 0}
                    for g in self.env[M_APP].read_group(
                        self._app_domain(f, bounds), ['duration_seconds:sum'], ['app_name'],
                        lazy=False)]
            out['app_seconds'] = sum(r['value'] for r in rows)
            out['apps'] = dl.top_n(rows, TOP, _('Other'))
            for row in out['apps']:
                row['label_time'] = dl.fmt_duration(row['value'])
        if caps['domain'] and want('domain'):
            rows = [{'label': g['domain'] or _('(unknown)'), 'value': g['visit_count'] or 0}
                    for g in self.env[M_DOMAIN].read_group(
                        self._mon_domain(f, bounds), ['visit_count:sum'], ['domain'], lazy=False)]
            out['domains'] = dl.top_n(rows, TOP, _('Other'))
        if caps['events'] and f['category'] in (None, 'session', 'usb', 'network', 'alert'):
            dom = self._mon_domain(f, bounds)
            if f['category']:
                dom.append(('category', '=', f['category']))
            counts = {g['category']: g['__count'] for g in self.env[M_EVENT].read_group(
                dom, ['category'], ['category'], lazy=False)}
            out['events'] = [{'key': k, 'label': lbl, 'value': counts.get(k, 0)} for k, lbl in (
                ('session', _('Login / logout')), ('usb', _('USB')), ('network', _('Network')),
                ('alert', _('Security alerts')))]
        out['active_label'] = dl.fmt_duration(out['active_seconds'])
        out['idle_label'] = dl.fmt_duration(out['idle_seconds'])
        out['active_pct'] = dl.pct(out['active_seconds'],
                                   out['active_seconds'] + out['idle_seconds'])
        return out

    @api.model
    def get_activity(self, filters=None):
        f = self._filters(filters)
        caps = self._caps()
        if not (caps['activity'] or caps['app'] or caps['domain'] or caps['events']):
            return {'denied': True}
        bounds = self._bounds(f)
        out = self._activity_block(f, caps, bounds)
        out['employees'] = self._employee_rows(f, caps, bounds)
        out['screenshots'] = (self.env[M_SHOT].search_count(
            self._mon_domain(f, bounds, 'captured_at')) if caps['screenshots'] else None)
        out['camera'] = (self.env[M_CAMERA].search_count(
            self._mon_domain(f, bounds, 'requested_at')) if caps['camera'] else None)
        out['caps'] = caps
        out['filters'] = f
        return out

    def _employee_rows(self, f, caps, bounds, limit=EMPLOYEE_ROWS):
        """One line per employee: active, idle and application time in the range."""
        if not (caps['activity'] or caps['app']):
            return []
        rows = {}

        def row(value):
            eid, label = self._m2o(value, _('Computer without employee'))
            return rows.setdefault(eid, {'id': eid, 'label': label, 'active_seconds': 0,
                                         'idle_seconds': 0, 'app_seconds': 0})
        if caps['activity']:
            for g in self.env[M_ACTIVITY].read_group(
                    self._mon_domain(f, bounds), ['duration_seconds:sum'],
                    ['employee_id', 'state'], lazy=False):
                key = 'active_seconds' if g['state'] == 'active' else 'idle_seconds'
                row(g['employee_id'])[key] += g['duration_seconds'] or 0
        if caps['app']:
            for g in self.env[M_APP].read_group(
                    self._app_domain(f, bounds), ['duration_seconds:sum'], ['employee_id'],
                    lazy=False):
                row(g['employee_id'])['app_seconds'] += g['duration_seconds'] or 0
        ordered = sorted(rows.values(), key=lambda r: -(r['active_seconds'] + r['app_seconds']))
        ordered = ordered[:limit]
        departments = {e.id: e.department_id.name for e in
                       self.env['hr.employee'].sudo().browse([r['id'] for r in ordered if r['id']])}
        for r in ordered:
            r['department'] = departments.get(r['id']) or ''
            r['active_label'] = dl.fmt_duration(r['active_seconds'])
            r['idle_label'] = dl.fmt_duration(r['idle_seconds'])
            r['app_label'] = dl.fmt_duration(r['app_seconds'])
            r['active_pct'] = dl.pct(r['active_seconds'], r['active_seconds'] + r['idle_seconds'])
        return ordered

    @api.model
    def get_employee_detail(self, employee_id, filters=None):
        """Everything recorded about one employee in the range. The caller must already be able
        to see that employee through the record rules; anything else is refused."""
        eid = dl.clean_id(employee_id)
        if not eid:
            raise UserError(_('Choose an employee.'))
        base = filters if isinstance(filters, dict) else {}
        f = self._filters(dict(base, employee_id=eid))
        caps = self._caps()
        if not self._employee_visible(eid, caps):
            raise AccessError(_('You are not allowed to see records of this employee.'))
        bounds = self._bounds(f)
        employee = self.env['hr.employee'].sudo().browse(eid)
        devices = self.env[M_DEVICE].search([('employee_id', '=', eid)])
        out = self._activity_block(f, caps, bounds)
        out.update({
            'employee': {'id': eid, 'name': employee.name,
                         'department': employee.department_id.name or ''},
            'devices': [{'id': d.id, 'name': d.name, 'status': d.display_status} for d in devices],
            'sessions': [], 'device_events': [], 'browser_logins': [], 'screenshots': [],
            'camera': [], 'caps': caps, 'filters': f,
        })
        mon = self._mon_domain(f, bounds)
        if caps['events']:
            Event = self.env[M_EVENT]
            if f['category'] in (None, 'session'):
                out['sessions'] = [
                    {'at': self._dt(e.occurred_at), 'text': e.summary or e.kind or '',
                     'device': self._name_of(e.device_id)}
                    for e in Event.search(mon + [('category', '=', 'session')],
                                          order='occurred_at desc', limit=DETAIL_ROWS)]
            if f['category'] in (None, 'usb', 'network', 'alert'):
                dom = mon + [('category', 'in', ('usb', 'network', 'alert'))]
                if f['category']:
                    dom = mon + [('category', '=', f['category'])]
                out['device_events'] += [
                    {'at': self._dt(e.occurred_at), 'kind': self._selection_label(e, 'category'),
                     'severity': e.severity or '', 'text': e.summary or e.kind or '',
                     'device': self._name_of(e.device_id)}
                    for e in Event.search(dom, order='occurred_at desc', limit=DETAIL_ROWS)]
        if caps['device_log'] and devices and f['category'] is None:
            out['device_events'] += [
                {'at': self._dt(e.at), 'kind': _('Computer'), 'severity': '',
                 'text': '%s%s' % (self._selection_label(e, 'event'),
                                   ' - %s' % e.note if e.note else ''),
                 'device': self._name_of(e.device_id)}
                for e in self.env[M_DEVLOG].search(
                    [('device_id', 'in', devices.ids), ('at', '>=', bounds[0]), ('at', '<', bounds[1])],
                    order='at desc, id desc', limit=DETAIL_ROWS)]
        out['device_events'] = dl.merge_recent([out['device_events']], DETAIL_ROWS)
        if caps['login_log']:
            out['browser_logins'] = [
                {'at': self._dt(e.at), 'event': self._selection_label(e, 'event'),
                 'outcome': e.outcome or '', 'device': self._name_of(e.device_id),
                 'ip': e.ip or ''}
                for e in self.env[M_LOGIN].search(
                    [('user_id.employee_id', '=', eid), ('at', '>=', bounds[0]),
                     ('at', '<', bounds[1])], order='at desc, id desc', limit=DETAIL_ROWS)]
        if caps['screenshots']:
            # Metadata only. The picture itself is opened through the audited viewer.
            out['screenshots'] = [
                {'id': s.id, 'at': self._dt(s.captured_at), 'device': self._name_of(s.device_id),
                 'size': '%sx%s' % (s.width, s.height), 'kb': round((s.size_bytes or 0) / 1024),
                 'expires_at': self._dt(s.expires_at), 'views': s.view_count}
                for s in self.env[M_SHOT].search(
                    self._mon_domain(f, bounds, 'captured_at'), order='captured_at desc',
                    limit=DETAIL_ROWS)]
        if caps['camera']:
            out['camera'] = [
                {'id': c.id, 'at': self._dt(c.requested_at), 'device': self._name_of(c.device_id),
                 'state': self._selection_label(c, 'state'), 'by': c.requested_by_name or '',
                 'seconds': c.duration_seconds, 'reason': c.reason or ''}
                for c in self.env[M_CAMERA].search(
                    self._mon_domain(f, bounds, 'requested_at'), order='requested_at desc',
                    limit=DETAIL_ROWS)]
        self.env[M_AUDIT]._record('employee_view', employee.name, filters=f)
        return out

    def _employee_visible(self, eid, caps):
        if self.env[M_DEVICE].search_count([('employee_id', '=', eid)], limit=1):
            return True
        for model, flag in ((M_ACTIVITY, 'activity'), (M_APP, 'app'), (M_EVENT, 'events')):
            if caps[flag] and self.env[model].search_count([('employee_id', '=', eid)], limit=1):
                return True
        return False

    # ================================================================== security panel
    @api.model
    def get_security(self, filters=None):
        f = self._filters(filters)
        caps = self._caps()
        bounds = self._bounds(f)
        out = {'caps': caps, 'sessions': [], 'alerts': [], 'device_alerts': [], 'recent': []}
        if caps['sessions']:
            out['sessions'] = [
                {'id': s.id, 'login': s.user_id.sudo().login, 'employee': self._name_of(s.employee_id),
                 'device': self._name_of(s.device_id), 'ip': s.public_ip or '',
                 'issued_at': self._dt(s.issued_at), 'last_seen': self._dt(s.last_seen_at),
                 'idle_expires_at': self._dt(s.idle_expires_at), 'expires_at': self._dt(s.expires_at)}
                for s in self.env[M_SESSION].search(
                    self._session_domain(f), order='last_seen_at desc', limit=LIST_LIMIT)]
        if caps['alerts']:
            out['alerts'] = [
                {'id': a.id, 'name': a.name, 'severity': a.severity, 'state': a.state,
                 'kind': self._selection_label(a, 'kind'), 'count': a.count,
                 'last_at': self._dt(a.last_at), 'user': self._name_of(a.user_id)}
                for a in self.env[M_ALERT].search(
                    self._alert_domain(f), order='last_at desc, id desc', limit=LIST_LIMIT)]
        if caps['events']:
            out['device_alerts'] = [
                {'at': self._dt(e.occurred_at), 'severity': e.severity or '',
                 'text': e.summary or e.kind or '', 'device': self._name_of(e.device_id),
                 'employee': self._name_of(e.employee_id)}
                for e in self.env[M_EVENT].search(
                    self._device_alert_domain(f, bounds), order='occurred_at desc, id desc',
                    limit=LIST_LIMIT)]
        out['recent'] = self._recent_admin(caps)
        return out

    def _recent_admin(self, caps):
        """What administrators did lately, from the append-only logs the caller may read."""
        feeds = []
        if caps['device_log']:
            feeds.append([
                {'at': self._dt(r.at), 'source': _('Computer'),
                 'event': self._selection_label(r, 'event'), 'actor': self._name_of(r.actor_user_id),
                 'target': self._name_of(r.device_id), 'note': r.note or ''}
                for r in self.env[M_DEVLOG].search(
                    [('actor_type', '=', 'user')], order='at desc, id desc', limit=ADMIN_FEED)])
        if caps['license_log']:
            feeds.append([
                {'at': self._dt(r.at), 'source': _('Licence'),
                 'event': self._selection_label(r, 'event'), 'actor': self._name_of(r.actor_user_id),
                 'target': self._name_of(r.license_id), 'note': r.note or ''}
                for r in self.env[M_LICLOG].search(
                    [('actor_type', '=', 'user')], order='at desc, id desc', limit=ADMIN_FEED)])
        if caps['capture_audit']:
            feeds.append([
                {'at': self._dt(r.at), 'source': _('Capture'),
                 'event': self._selection_label(r, 'event'), 'actor': r.actor_name or '',
                 'target': self._name_of(r.device_id), 'note': r.note or ''}
                for r in self.env[M_CAPAUDIT].search(
                    [('actor_type', '=', 'user')], order='at desc, id desc', limit=ADMIN_FEED)])
        if caps['login_log']:
            feeds.append([
                {'at': self._dt(r.at), 'source': _('Browser'),
                 'event': self._selection_label(r, 'event'), 'actor': self._name_of(r.actor_user_id),
                 'target': self._name_of(r.user_id), 'note': r.reason or ''}
                for r in self.env[M_LOGIN].search(
                    [('actor_user_id', '!=', False)], order='at desc, id desc', limit=ADMIN_FEED)])
        if caps['audit']:
            feeds.append([
                {'at': self._dt(r.at), 'source': _('Dashboard'),
                 'event': self._selection_label(r, 'action'), 'actor': self._name_of(r.user_id),
                 'target': r.summary or '', 'note': ''}
                for r in self.env[M_AUDIT].search([], order='at desc, id desc', limit=ADMIN_FEED)])
        return dl.merge_recent(feeds, ADMIN_FEED)

    # ================================================================== drill-down
    @api.model
    def get_drilldown(self, key, filters=None, value=None):
        """The standard Odoo list (with pivot / graph where they exist) behind a number. Built
        from the same domains as the numbers, so the count always matches the list."""
        f = self._filters(filters)
        bounds = self._bounds(f)
        value = dl.clean_text(value)
        dev_dom = self._device_domain(f)
        status = {'devices_online': 'approved', 'devices_offline': 'offline',
                  'devices_pending': 'pending', 'devices_suspended': 'suspended',
                  'devices_revoked': 'revoked'}
        tree_form = [[False, 'tree'], [False, 'form']]
        analysis = [[False, 'tree'], [False, 'pivot'], [False, 'graph']]
        if key == 'devices_all':
            model, name, dom, views = M_DEVICE, _('Computers'), dev_dom, tree_form
        elif key in status:
            model, name, views = M_DEVICE, _('Computers'), tree_form
            dom = dev_dom + [('display_status', '=', status[key])]
        elif key.startswith('health_') and key[7:] in self._health_domains(f):
            model, name, views = M_DEVICE, _('Computers needing attention'), tree_form
            dom = self._health_domains(f)[key[7:]]
        elif key == 'employee_devices':
            eid = dl.clean_id(value)
            model, name, views = M_DEVICE, _('Computers'), tree_form
            dom = [('employee_id', '=', eid or 0)]
        elif key in ('licenses_active', 'licenses_expired', 'licenses_expiring'):
            model, name, views = M_LICENSE, _('Licences'), tree_form
            dom = {'licenses_active': [('state', '=', 'active')],
                   'licenses_expired': [('state', '=', 'expired')],
                   'licenses_expiring': self._expiring_domain()}[key]
        elif key == 'sessions':
            model, name, dom, views = (M_SESSION, _('Active browser sessions'),
                                       self._session_domain(f), tree_form)
        elif key == 'alerts':
            model, name, dom, views = (M_ALERT, _('Open security alerts'),
                                       self._alert_domain(f), tree_form)
        elif key == 'device_alerts':
            model, name, dom, views = (M_EVENT, _('Device security alerts'),
                                       self._device_alert_domain(f, bounds), [[False, 'tree']])
        elif key == 'apps':
            model, name, dom, views = M_APP, _('Application usage'), self._app_domain(f, bounds), analysis
            if value:
                dom = dom + [('app_name', '=', value)]
        elif key == 'domains':
            model, name, dom, views = M_DOMAIN, _('Website domains'), self._mon_domain(f, bounds), analysis
            if value:
                dom = dom + [('domain', '=', value)]
        elif key == 'activity':
            model, name, dom, views = M_ACTIVITY, _('Active / idle time'), self._mon_domain(f, bounds), analysis
            if value in ('active', 'idle'):
                dom = dom + [('state', '=', value)]
        elif key == 'events':
            model, name, dom, views = M_EVENT, _('Computer events'), self._mon_domain(f, bounds), [[False, 'tree']]
            if value in ('session', 'usb', 'network', 'alert'):
                dom = dom + [('category', '=', value)]
        elif key == 'screenshots':
            model, name, dom, views = (M_SHOT, _('Screenshot records'),
                                       self._mon_domain(f, bounds, 'captured_at'), tree_form)
        elif key == 'camera':
            model, name, dom, views = (M_CAMERA, _('Camera sessions'),
                                       self._mon_domain(f, bounds, 'requested_at'), tree_form)
        else:
            raise UserError(_('Unknown report.'))
        self._require_read(model)
        return {'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
                'views': views, 'domain': dom, 'target': 'current',
                'context': {'create': False, 'delete': False}}

    # ================================================================== owner actions
    @api.model
    def device_action(self, device_id, action):
        """Approve / resume / reinstate run now; reject / suspend / revoke open the existing
        reason form. The device model checks the caller's role again."""
        device = self.env[M_DEVICE].search([('id', '=', dl.clean_id(device_id) or 0)])
        if not device:
            raise AccessError(_('This computer is not available to you.'))
        if action in DEVICE_ACTION_METHOD:
            getattr(device, DEVICE_ACTION_METHOD[action])()
            self.env[M_AUDIT]._record('device_action', '%s: %s' % (action, device.name))
            return {'done': True}
        if action in NEEDS_REASON:
            # Logged by the device model itself when the reason form is confirmed.
            return {'action': device.with_context(sg_reason_action=action).action_open_reason_wizard()}
        raise UserError(_('Unknown action.'))

    @api.model
    def revoke_session(self, session_id):
        session = self.env[M_SESSION].search([('id', '=', dl.clean_id(session_id) or 0)])
        if not session:
            raise AccessError(_('This session is not available to you.'))
        label = session.name
        session.action_revoke()          # checks the Browser Users Manager role
        self.env[M_AUDIT]._record('session_revoke', label)
        return {'done': True}

    # ================================================================== export
    @api.model
    def export_csv(self, kind, filters=None, table=None):
        """-> (bytes, file name, row count). Same rules as the screen: the caller's rights, the
        same filters, capped rows, formula-safe cells, and an audit entry."""
        f = self._filters(filters)
        bounds = self._bounds(f)
        caps = self._caps()
        builders = {
            'devices': ('devices', caps['devices'], self._rows_devices),
            'activity': ('activity', caps['activity'], self._rows_activity),
            'apps': ('apps', caps['app'], self._rows_apps),
            'domains': ('domains', caps['domain'], self._rows_domains),
            'events': ('events', caps['events'], self._rows_events),
            'screenshots': ('screenshots', caps['screenshots'], self._rows_screenshots),
        }
        if kind not in builders:
            raise UserError(_('Unknown export.'))
        _label, allowed, builder = builders[kind]
        if not allowed:
            raise AccessError(_('You are not allowed to export this data.'))
        header, rows = builder(f, bounds, dl.normalize_table(table))
        rows = rows[:dl.EXPORT_ROW_LIMIT]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(header)
        for row in rows:
            writer.writerow([dl.csv_safe(cell) for cell in row])
        name = 'secure_guard_%s_%s_%s.csv' % (kind, f['date_from'], f['date_to'])
        self.env[M_AUDIT]._record('export', kind, rows=len(rows), filters=f)
        return ('﻿' + buf.getvalue()).encode('utf-8'), name, len(rows)

    def _rows_devices(self, f, bounds, t):
        dom = self._device_domain(f)
        if t['status']:
            dom.append(('display_status', '=', t['status']))
        if t['q']:
            dom += self._search_terms(t['q'])
        records = self.env[M_DEVICE].search(dom, order='name', limit=dl.EXPORT_ROW_LIMIT)
        header = ['Device ID', 'Computer', 'Employee', 'Department', 'Office', 'Operating system',
                  'Public IP (seen by server)', 'Agent status', 'Authorization status',
                  'Agent version', 'Last active (UTC)', 'Registered (UTC)']
        rows = []
        for r in records:
            _key, label = dl.classify_agent(r.state, r.presence, r.last_connection)
            rows.append([r.code, r.name, self._name_of(r.employee_id), self._name_of(r.department_id),
                         self._name_of(r.office_id), r.os, r.public_ip, label,
                         dict(device_logic.STATES).get(r.state, r.state), r.agent_version,
                         self._dt(r.last_connection), self._dt(r.registered_at)])
        return header, rows

    def _rows_activity(self, f, bounds, t):
        rows = self._employee_rows(f, self._caps(), bounds, limit=dl.EXPORT_ROW_LIMIT)
        header = ['Employee', 'Department', 'Active (minutes)', 'Idle (minutes)', 'Active %',
                  'Application time (minutes)']
        return header, [[r['label'], r['department'], round(r['active_seconds'] / 60, 1),
                         round(r['idle_seconds'] / 60, 1), r['active_pct'],
                         round(r['app_seconds'] / 60, 1)] for r in rows]

    def _rows_apps(self, f, bounds, t):
        groups = self.env[M_APP].read_group(
            self._app_domain(f, bounds), ['duration_seconds:sum'], ['employee_id', 'app_name'],
            lazy=False, limit=dl.EXPORT_ROW_LIMIT)
        rows = [[self._m2o(g['employee_id'], '')[1], g['app_name'],
                 round((g['duration_seconds'] or 0) / 60, 1)] for g in groups]
        rows.sort(key=lambda r: (r[0], -r[2]))
        return ['Employee', 'Application', 'Minutes'], rows

    def _rows_domains(self, f, bounds, t):
        groups = self.env[M_DOMAIN].read_group(
            self._mon_domain(f, bounds), ['visit_count:sum'], ['employee_id', 'domain'],
            lazy=False, limit=dl.EXPORT_ROW_LIMIT)
        rows = [[self._m2o(g['employee_id'], '')[1], g['domain'], g['visit_count'] or 0]
                for g in groups]
        rows.sort(key=lambda r: (r[0], -r[2]))
        return ['Employee', 'Website domain', 'Visits'], rows

    def _rows_events(self, f, bounds, t):
        dom = self._mon_domain(f, bounds)
        if f['category'] in ('session', 'usb', 'network', 'alert'):
            dom.append(('category', '=', f['category']))
        records = self.env[M_EVENT].search(dom, order='occurred_at desc', limit=dl.EXPORT_ROW_LIMIT)
        header = ['Time (UTC)', 'Employee', 'Computer', 'Category', 'Event', 'Severity', 'Summary']
        return header, [[self._dt(r.occurred_at), self._name_of(r.employee_id),
                         self._name_of(r.device_id), self._selection_label(r, 'category'), r.kind,
                         r.severity, r.summary] for r in records]

    def _rows_screenshots(self, f, bounds, t):
        records = self.env[M_SHOT].search(
            self._mon_domain(f, bounds, 'captured_at'), order='captured_at desc',
            limit=dl.EXPORT_ROW_LIMIT)
        header = ['Captured (UTC)', 'Employee', 'Computer', 'Size (KB)', 'Deleted on (UTC)', 'Views']
        return header, [[self._dt(r.captured_at), self._name_of(r.employee_id),
                         self._name_of(r.device_id), round((r.size_bytes or 0) / 1024),
                         self._dt(r.expires_at), r.view_count] for r in records]
