# -*- coding: utf-8 -*-
"""REST logic for screenshots and camera sessions. Extends the device service, so every call goes
through the same authentication, tenant resolution, rate limiting and approval gate.

``screenshot`` order of checks (nothing is stored until all of them pass):
    authenticated installation -> agent product -> licence valid -> computer approved
    -> screenshot permitted for THIS computer now (owner toggle, company switch, notice, acknowledgement)
    -> picture valid (size, JPEG structure, declared size, SHA-256, time window)
    -> not a duplicate -> frequency and daily limit -> encrypt and store.

Camera: the server only ever OFFERS a session (signed, with the requester's name and reason) and records
the employee's answer. It has no way to start a camera without that answer.
"""
import logging
from datetime import datetime, time

from psycopg2 import IntegrityError

from odoo import _, fields, models

from odoo.addons.secure_guard_license.models.errors import SGError, bad_request
from odoo.addons.secure_guard_device.models import crypto_bridge, device_service

from . import capture_logic as cl
from odoo.addons.secure_guard_license.models.rpc_guard import service_only

_logger = logging.getLogger(__name__)

device_service.RATE_LIMITS.setdefault('screenshots', (90, 3600))
device_service.RATE_LIMITS.setdefault('camera', (240, 600))


@service_only
class SecureGuardCaptureService(models.AbstractModel):
    _inherit = 'secure.guard.device.service'

    # ================================================================== screenshots
    def screenshot(self, company, activation, body, ip):
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'screenshots')
        self._rate('screenshots', activation.install_id)
        dev = device.sudo()
        if 'screenshot' not in dev._monitor_enabled_options():
            self._log_once_per_hour(dev, 'screenshots', 'events_refused', ip,
                                    'The computer sent a screenshot that is not permitted right now')
            raise SGError('sg.capture.not_permitted',
                          'Screen capture is not permitted for this computer.', 403)
        now = self._server_now()
        try:
            clean = cl.validate_screenshot_upload(body, now)
        except cl.CaptureError as exc:
            raise SGError('sg.capture.rejected', 'The picture was refused.', 422,
                          details={'reason': exc.code}) from None
        Shot = self.env['secure.guard.screenshot'].sudo()
        if Shot.search_count([('device_id', '=', dev.id), ('capture_uid', '=', clean['capture_id'])]):
            self._touch(device, ip)
            return {'accepted': True, 'duplicate': True}
        day_start = datetime.combine(now.date(), time.min)
        today = Shot.search_count([('device_id', '=', dev.id), ('received_at', '>=', day_start)])
        limit = cl.throttle_check(dev.cap_last_screenshot_at, now, dev._cap_interval_seconds(), today,
                                  dev.company_id.sudo().sg_cap_shot_daily_cap)
        if limit:
            raise SGError('sg.capture.' + limit, 'Too many pictures for this computer.', 409,
                          details={'reason': limit})
        try:
            with self.env.cr.savepoint():
                rec = Shot._store(dev, clean, now)
        except IntegrityError:                          # two uploads of the same picture at once
            return {'accepted': True, 'duplicate': True}
        dev.with_context(tracking_disable=True).write({'cap_last_screenshot_at': now})
        self._touch(device, ip)
        return {'accepted': True, 'duplicate': False,
                'expires_at': rec.expires_at.strftime('%Y-%m-%dT%H:%M:%SZ')}

    # ================================================================== camera
    def camera(self, company, activation, body, ip):
        """What the computer should show right now: an open request (signed) and/or the running
        session. Polled by the agent every 15 s (every 5 s while a session runs)."""
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'camera')
        self._rate('camera', activation.install_id)
        dev = device.sudo()
        now = self._server_now()
        permitted = 'camera' in dev._monitor_enabled_options()
        out = {'request': None, 'active': None, 'server_time': self._iso_now()}
        company = company.sudo()
        for session in dev.camera_session_ids.filtered(lambda s: s.state in ('requested', 'offered', 'active')):
            if not permitted:
                session._close_open('policy', _('The camera permission was withdrawn.'))
                continue
            if session.state in ('requested', 'offered'):
                if cl.camera_request_expired(session.requested_at, now):
                    session._apply('expire', note=_('Not answered in time.'))
                    continue
                session._apply('offer', actor_type='system', ip=ip)
                company._sg_ensure_signing_key()
                doc = {
                    'tenant': company.sg_tenant_slug, 'device_id': activation.install_id,
                    'session_id': session.public_id, 'requested_by': session.requested_by_name,
                    'reason': session.reason, 'max_seconds': session.max_seconds,
                    'requested_at': session.requested_at.strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'expires_at': (session.requested_at + cl.CAMERA_REQUEST_TTL).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'issued_at': self._iso_now(),
                }
                out['request'] = crypto_bridge.sign_lease(
                    company._sg_signing_private_der(), company.sg_signing_key_id, doc)
            else:
                out['active'] = {
                    'session_id': session.public_id, 'max_seconds': session.max_seconds,
                    'started_at': session.started_at.strftime('%Y-%m-%dT%H:%M:%SZ'),
                }
        self._touch(device, ip)
        return out

    def _camera_session(self, dev, body):
        sid = body.get('session_id')
        if not isinstance(sid, str) or not (16 <= len(sid) <= 64) or not sid.isalnum():
            raise bad_request('Field "session_id" is not valid.')
        session = self.env['secure.guard.camera.session'].sudo().search(
            [('public_id', '=', sid), ('device_id', '=', dev.id)], limit=1)
        if not session:
            raise SGError('sg.camera.not_found', 'There is no such camera session.', 404)
        return session

    @staticmethod
    def _clean_account(body):
        account = body.get('account')
        if account is None:
            return None
        if not (isinstance(account, str) and 0 < len(account.strip()) <= 128
                and not any(ord(c) < 32 for c in account)):
            raise bad_request('Field "account" is not valid.')
        return account.strip()

    def camera_respond(self, company, activation, body, ip):
        """The employee pressed Allow or Decline on the computer."""
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'camera')
        self._rate('camera', activation.install_id)
        if set(body) - {'session_id', 'decision', 'account'}:
            raise bad_request('Unexpected field(s).')
        dev = device.sudo()
        session = self._camera_session(dev, body)
        decision = body.get('decision')
        if decision not in ('allow', 'decline'):
            raise bad_request('Field "decision" must be allow or decline.')
        account = self._clean_account(body)
        now = self._server_now()
        if session.state == 'active' and decision == 'allow':       # a repeated answer (retry)
            return self._camera_answer(session)
        if session.state in ('requested', 'offered') and cl.camera_request_expired(session.requested_at, now):
            session._apply('expire', note=_('Answered too late.'))
        if decision == 'allow' and session.state in ('requested', 'offered') \
                and 'camera' not in dev._monitor_enabled_options():
            session._apply('cancel', note=_('The camera permission was withdrawn before the answer.'))
        try:
            session._apply(decision, actor_type='employee', actor_name=account or dev.name, ip=ip,
                           account=account, note=_('Answered on the computer.'))
        except cl.CameraTransitionError:
            raise SGError('sg.camera.not_open', 'This camera request is no longer open.', 409,
                          details={'state': session.state}) from None
        self._touch(device, ip)
        return self._camera_answer(session)

    def camera_end(self, company, activation, body, ip):
        """The computer ended the session (employee pressed End, time limit, policy lost)."""
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'camera')
        self._rate('camera', activation.install_id)
        if set(body) - {'session_id', 'reason', 'account'}:
            raise bad_request('Unexpected field(s).')
        dev = device.sudo()
        session = self._camera_session(dev, body)
        reason = body.get('reason')
        if reason not in cl.CAMERA_AGENT_END_REASONS:
            raise bad_request('Field "reason" is not valid.')
        account = self._clean_account(body)
        if session.state == 'active':
            session._apply('end', actor_type='employee' if reason == 'employee' else 'system',
                           actor_name=account if reason == 'employee' else dev.name, ip=ip,
                           ended_by=reason, account=account)
        self._touch(device, ip)
        return self._camera_answer(session)

    @staticmethod
    def _camera_answer(session):
        return {'session_id': session.public_id, 'state': session.state,
                'started_at': session.started_at and session.started_at.strftime('%Y-%m-%dT%H:%M:%SZ') or None,
                'max_seconds': session.max_seconds}
