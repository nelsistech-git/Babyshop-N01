# -*- coding: utf-8 -*-
"""REST logic for the monitoring endpoints. Extends the device service so that every call goes
through the same authentication, tenant resolution, rate limiting and approval gate.

Order of checks for ``events`` (nothing is stored until all of them pass for that event):
    authenticated installation -> agent product -> licence valid -> computer approved
    -> batch shape -> per event: category permitted for THIS computer now (toggle, notice,
    acknowledgement) -> field whitelist -> timestamp window -> domain exclusion -> duplicate.
"""
import json
import logging

from psycopg2 import IntegrityError

from odoo import _, fields, models

from odoo.addons.secure_guard_license.models.errors import SGError, bad_request
from odoo.addons.secure_guard_device.models import crypto_bridge, device_service

from . import monitor_logic
from odoo.addons.secure_guard_license.models.rpc_guard import service_only

_logger = logging.getLogger(__name__)

# One upload batch holds at most 200 events; 60 batches per 5 minutes per installation is ample.
device_service.RATE_LIMITS.setdefault('events', (60, 300))

# category -> (model, how to map the clean data to columns)
MODEL_FOR = {
    'app_usage': 'secure.guard.monitor.app.usage',
    'domain': 'secure.guard.monitor.domain.visit',
    'activity': 'secure.guard.monitor.activity',
    'session': 'secure.guard.monitor.event',
    'usb': 'secure.guard.monitor.event',
    'network': 'secure.guard.monitor.event',
    'alert': 'secure.guard.monitor.event',
    'screenshot': 'secure.guard.monitor.event',
}


@service_only
class SecureGuardMonitorService(models.AbstractModel):
    _inherit = 'secure.guard.device.service'

    # ================================================================== notice
    def notice(self, company, activation, body, ip):
        """The signed notice text for this computer (what the tray window shows)."""
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'notice')
        notice = self.env['secure.guard.monitor.notice']._current(company)
        if not notice:
            return {'notice': None}
        company = company.sudo()
        company._sg_ensure_signing_key()
        doc = {
            'tenant': company.sg_tenant_slug, 'device_id': activation.install_id,
            'notice_version': notice.version, 'title': notice.title, 'body': notice.body,
            'contact': notice.contact or '', 'retention_days': company.sg_mon_retention_days,
            'ack_required': bool(company.sg_mon_require_ack),
            'issued_at': self._iso_now(),
        }
        signed = crypto_bridge.sign_lease(company._sg_signing_private_der(),
                                          company.sg_signing_key_id, doc)
        return {'notice': signed, 'acknowledged_version': device.mon_notice_acked_version}

    def notice_ack(self, company, activation, body, ip):
        """An employee pressed "I have read this notice" on the computer."""
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'notice_ack')
        self._rate('api', activation.install_id)
        extra = set(body) - {'notice_version', 'account'}
        if extra:
            raise bad_request('Unexpected field(s).')
        version = body.get('notice_version')
        if isinstance(version, bool) or not isinstance(version, int):
            raise bad_request('Field "notice_version" must be an integer.')
        account = body.get('account')
        if account is not None and not (isinstance(account, str) and 0 < len(account.strip()) <= 128
                                        and not any(ord(c) < 32 for c in account)):
            raise bad_request('Field "account" is not valid.')
        notice = self.env['secure.guard.monitor.notice']._current(company)
        if not notice or notice.version != version:
            raise SGError('sg.notice.outdated',
                          'That notice is no longer the current one.', 409,
                          details={'current_version': notice.version or 0})
        now = self._server_now()
        Ack = self.env['secure.guard.monitor.notice.ack'].sudo()
        Ack.create({'device_id': device.id, 'notice_id': notice.id, 'notice_version': version,
                    'acknowledged_at': now, 'account': (account or '').strip() or False,
                    'employee_id': device.employee_id.id or False})
        device.sudo().with_context(tracking_disable=True).write({
            'mon_notice_acked_version': version, 'mon_notice_acked_on': now,
            'mon_notice_acked_by': (account or '').strip() or False})
        self.env['secure.guard.device.log'].record(
            device, 'notice_acknowledged', actor_type='device', ip=ip,
            note=_('Notice version %s', version), details={'version': version})
        self._touch(device, ip)
        return {'acknowledged_version': version}

    # ================================================================== events
    def events(self, company, activation, body, ip):
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'events')
        self._rate('events', activation.install_id)
        try:
            batch_id, raws = monitor_logic.validate_batch(body)
        except ValueError as exc:
            raise bad_request('Batch rejected: %s.' % exc) from None
        dev = device.sudo()
        now = self._server_now()
        enabled = dev._monitor_enabled_options()

        results, fresh = [], []
        seen = {}
        incoming_ids = [r.get('event_id') for r in raws if isinstance(r, dict)
                        and isinstance(r.get('event_id'), str)]
        known = self._known_event_ids(dev, incoming_ids)
        refused_disabled = False
        for raw in raws:
            eid = raw.get('event_id') if isinstance(raw, dict) else None
            try:
                ev = monitor_logic.validate_event(raw, now, enabled)
            except monitor_logic.EventError as exc:
                refused_disabled |= exc.code == 'category_disabled'
                results.append({'event_id': eid if isinstance(eid, str) else None,
                                'status': 'rejected', 'reason': exc.code})
                continue
            if ev['event_id'] in known or ev['event_id'] in seen:
                results.append({'event_id': ev['event_id'], 'status': 'duplicate'})
                continue
            seen[ev['event_id']] = True
            fresh.append(ev)
            results.append({'event_id': ev['event_id'], 'status': 'accepted'})

        if fresh:
            self._store_events(dev, fresh, now, results)
            dev.with_context(tracking_disable=True).write({'mon_last_event_at': now})
        if refused_disabled:
            self._log_once_per_hour(
                dev, 'events', 'events_refused', ip,
                'The computer sent events for a category that is not permitted right now')
        self._touch(device, ip)
        return {'batch_id': batch_id, 'results': results,
                'summary': monitor_logic.summarize_results(results), 'server_time': self._iso_now()}

    # ------------------------------------------------------------------ helpers
    def _iso_now(self):
        return self._server_now().strftime('%Y-%m-%dT%H:%M:%SZ')

    def _known_event_ids(self, device, ids):
        known = set()
        if not ids:
            return known
        for model in sorted(set(MODEL_FOR.values())):
            rows = self.env[model].sudo().search_read(
                [('device_id', '=', device.id), ('event_uid', 'in', list(set(ids)))], ['event_uid'])
            known.update(r['event_uid'] for r in rows)
        return known

    def _common_vals(self, device, ev, now):
        return {
            'device_id': device.id, 'event_uid': ev['event_id'], 'occurred_at': ev['occurred_at'],
            'received_at': now,
            'delay_seconds': max(0, int((now - ev['occurred_at']).total_seconds())),
            'employee_id': device.employee_id.id or False,
            'department_id': device.department_id.id or False,
            'office_id': device.office_id.id or False,
        }

    def _row_vals(self, device, ev, now):
        vals = self._common_vals(device, ev, now)
        d, cat = ev['data'], ev['category']
        if cat == 'app_usage':
            vals.update(process_name=d['process_name'], app_name=d.get('app_name') or False,
                        duration_seconds=d['duration_seconds'], is_browser=bool(d.get('is_browser')))
        elif cat == 'domain':
            vals.update(domain=d['domain'], browser=d['browser'], visit_count=d['visit_count'])
        elif cat == 'activity':
            vals.update(state=d['state'], duration_seconds=d['duration_seconds'])
        else:
            Event = self.env['secure.guard.monitor.event']
            kind = d.get('kind') or d.get('action') or d.get('code') or d.get('trigger')
            vals.update(category=cat, kind=kind, severity=d.get('severity') or 'info',
                        summary=Event._summarize(cat, d),
                        data_json=json.dumps(d, sort_keys=True, separators=(',', ':')))
        return vals

    def _store_events(self, device, fresh, now, results):
        """Create rows. A unique-constraint race (two uploads of the same events at once) is
        resolved per event so one duplicate never loses the rest of the batch."""
        by_result = {r['event_id']: r for r in results if r.get('event_id')}
        for ev in fresh:
            model = self.env[MODEL_FOR[ev['category']]].sudo()
            try:
                with self.env.cr.savepoint():
                    model.create(self._row_vals(device, ev, now))
            except IntegrityError:
                by_result[ev['event_id']]['status'] = 'duplicate'
