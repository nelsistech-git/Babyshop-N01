# -*- coding: utf-8 -*-
"""Device REST API, mounted at /sg/api/v1 next to the licence and browser APIs.

Extends the licence controller so every API shares one transport layer (HTTPS enforcement,
size limits, error envelope, security headers, tenant resolution). Business rules live in
``secure.guard.device.service``. All endpoints are authenticated by the installation's device
token (Ed25519 challenge-response, see the licence API); there is no unauthenticated endpoint
here.
"""
from odoo import http
from odoo.http import request

from odoo.addons.secure_guard_license.controllers.main import BASE, SecureGuardLicenseController
from odoo.addons.secure_guard_license.models.errors import auth_failed

_ROUTE = SecureGuardLicenseController._route


class SecureGuardDeviceController(SecureGuardLicenseController):

    @staticmethod
    def _svc(c):
        return c.svc.env['secure.guard.device.service']

    @staticmethod
    def _query(*names):
        args = request.httprequest.args
        return {n: args.get(n) for n in names if args.get(n) is not None}

    def _agent_call(self, method, *, allow_revoked=False, query=()):
        """Handler for endpoints authenticated by the device token."""
        def run(c):
            act = c.svc.authenticate(c.company, c.bearer, allow_revoked=allow_revoked)
            body = dict(c.body, **self._query(*query)) if query else c.body
            return getattr(self._svc(c), method)(c.company, act, body, c.ip)
        return self._run(run, unknown_tenant=auth_failed)

    # ------------------------------------------------------------------ registration
    @http.route(BASE + '/devices/register', methods=['POST'], **_ROUTE)
    def devices_register(self, **_kw):
        return self._agent_call('register')

    @http.route(BASE + '/devices/me', methods=['GET'], **_ROUTE)
    def devices_me(self, **_kw):
        # allow_revoked: a revoked installation may still learn that it was revoked.
        return self._agent_call('me', allow_revoked=True)

    # ------------------------------------------------------------------ data (approved only)
    @http.route(BASE + '/devices/me/heartbeat', methods=['POST'], **_ROUTE)
    def devices_heartbeat(self, **_kw):
        return self._agent_call('heartbeat')

    @http.route(BASE + '/devices/me/health', methods=['POST'], **_ROUTE)
    def devices_health(self, **_kw):
        return self._agent_call('health')

    @http.route(BASE + '/devices/me/policy', methods=['GET'], **_ROUTE)
    def devices_policy(self, **_kw):
        return self._agent_call('policy', query=('have_version', 'have_not_after'))

    @http.route(BASE + '/devices/me/policy/ack', methods=['POST'], **_ROUTE)
    def devices_policy_ack(self, **_kw):
        return self._agent_call('policy_ack')

    # ------------------------------------------------------------------ updates
    @http.route(BASE + '/agent/updates/check', methods=['GET'], **_ROUTE)
    def agent_updates_check(self, **_kw):
        return self._agent_call('updates_check', query=('platform', 'current', 'channel'))

    @http.route(BASE + '/agent/updates/download/<int:release_id>', methods=['GET'], **_ROUTE)
    def agent_updates_download(self, release_id, **_kw):
        def run(c):
            act = c.svc.authenticate(c.company, c.bearer)
            raw, filename = self._svc(c).update_download(c.company, act, release_id, c.ip)
            return request.make_response(raw, headers=[
                ('Content-Type', 'application/octet-stream'),
                ('Content-Length', str(len(raw))),
                ('Content-Disposition', 'attachment; filename="%s"' % (
                    ''.join(ch for ch in filename if ch.isalnum() or ch in '._-') or 'agent')),
            ])
        return self._run(run, unknown_tenant=auth_failed)
