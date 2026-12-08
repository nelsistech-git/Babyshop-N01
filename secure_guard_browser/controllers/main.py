# -*- coding: utf-8 -*-
"""Browser authentication REST API, mounted at /sg/api/v1 next to the licence API.

Extends the licence controller so both share one transport layer (HTTPS enforcement, size
limits, error envelope, security headers, tenant resolution). Business rules live in
``secure.guard.browser.auth.service``.

Two kinds of credential are used:
* *device token* (licence API): proves which installation is calling - login, MFA,
  password change/forgot and refresh;
* *user access token* (this API): proves who is signed in - session status, heartbeat,
  config and logout.
"""
from odoo import http

from odoo.addons.secure_guard_license.controllers.main import BASE, SecureGuardLicenseController
from odoo.addons.secure_guard_license.models.errors import auth_failed


class SecureGuardBrowserController(SecureGuardLicenseController):

    @staticmethod
    def _svc(c):
        return c.svc.env['secure.guard.browser.auth.service']

    @staticmethod
    def _token(c):
        auth = c.bearer
        return auth[7:].strip() if auth.startswith('Bearer ') else ''

    def _device_call(self, method):
        """Handler for endpoints authenticated by the device token."""
        def run(c):
            act = c.svc.authenticate(c.company, c.bearer)
            return getattr(self._svc(c), method)(c.company, act, c.body, c.ip)
        return self._run(run, unknown_tenant=auth_failed)

    # ------------------------------------------------------------------ sign-in (device token)
    @http.route(BASE + '/browser/auth/login', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_login(self, **_kw):
        return self._device_call('login')

    @http.route(BASE + '/browser/auth/mfa/verify', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_mfa_verify(self, **_kw):
        return self._device_call('mfa_verify')

    @http.route(BASE + '/browser/auth/password/change', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_password_change(self, **_kw):
        return self._device_call('password_change')

    @http.route(BASE + '/browser/auth/password/forgot', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_password_forgot(self, **_kw):
        return self._device_call('password_forgot')

    @http.route(BASE + '/browser/auth/refresh', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_refresh(self, **_kw):
        return self._device_call('refresh')

    # ------------------------------------------------------------------ protected (user token)
    @http.route(BASE + '/browser/auth/logout', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_logout(self, **_kw):
        return self._run(lambda c: self._svc(c).logout(c.company, self._token(c), c.ip),
                         unknown_tenant=lambda: auth_failed())

    @http.route(BASE + '/browser/session/status', methods=['GET'], **SecureGuardLicenseController._route)
    def browser_session_status(self, **_kw):
        return self._run(lambda c: self._svc(c).session_status(
            c.company, self._token(c), c.ip), unknown_tenant=auth_failed)

    @http.route(BASE + '/browser/session/heartbeat', methods=['POST'], **SecureGuardLicenseController._route)
    def browser_session_heartbeat(self, **_kw):
        return self._run(lambda c: self._svc(c).session_status(
            c.company, self._token(c), c.ip, heartbeat=True), unknown_tenant=auth_failed)

    @http.route(BASE + '/browser/config', methods=['GET'], **SecureGuardLicenseController._route)
    def browser_config(self, **_kw):
        return self._run(lambda c: self._svc(c).client_config(
            c.company, self._token(c), c.ip), unknown_tenant=auth_failed)
