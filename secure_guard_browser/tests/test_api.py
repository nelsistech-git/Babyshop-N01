# -*- coding: utf-8 -*-
"""The browser API over real HTTP (werkzeug server started by HttpCase)."""
import json
import os
from unittest.mock import patch

from odoo.tests.common import HttpCase, tagged

from odoo.addons.secure_guard_license.tests.common import ENV_KEYS, FakeDevice

from .common import GOOD_PASSWORD

BASE = '/sg/api/v1'
FORBIDDEN = ('password_hash', 'password_history', 'mfa_secret', 'access_hash', 'refresh_hash',
             'serial_hash', 'private', 'fingerprint_hash')


@tagged('post_install', '-at_install')
class TestBrowserApi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        patcher = patch.dict(os.environ, ENV_KEYS)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.env.cr.execute('DELETE FROM secure_guard_license_throttle')
        cls.company = cls.env.company
        cls.company.sg_tenant_slug = 'acme-test'
        cls.env['ir.config_parameter'].sudo().set_param(
            'secure_guard_license.allow_insecure_http', '1')
        cls.env['secure.guard.browser.policy'].sudo().search(
            [('company_id', '=', cls.company.id)]).unlink()
        cls.env['secure.guard.browser.policy'].create({
            'company_id': cls.company.id, 'max_failed_attempts': 3, 'alert_after_failures': 2})
        cls.env['secure.guard.browser.config'].create({
            'company_id': cls.company.id, 'erp_url': 'https://erp.example.test/web'})
        lic, cls.serial = cls.env['secure.guard.license'].generate([{
            'company_id': cls.company.id,
            'plan_id': cls.env.ref('secure_guard_license.plan_annual').id}])[0]
        lic.action_activate()
        cls.dev = FakeDevice('http-pc')

    # ---------------------------------------------------------------- helpers
    def call(self, method, path, body=None, tenant='acme-test', bearer=None, serial=None):
        h = {}
        if tenant:
            h['X-SG-Tenant'] = tenant
        if serial:
            h['X-SG-License'] = serial
        if bearer:
            h['Authorization'] = 'Bearer ' + bearer
        data = None
        if method == 'POST':
            h['Content-Type'] = 'application/json'
            data = json.dumps(body or {}).encode()
        res = self.url_open(BASE + path, data=data, headers=h)
        try:
            payload = res.json()
        except ValueError:
            payload = None
        self.assertNotIn('Traceback', res.text)
        for key in FORBIDDEN:
            self.assertNotIn('"%s"' % key, res.text, 'response leaked %s' % key)
        return res, payload

    def err(self, res_payload, status, code):
        res, payload = res_payload
        self.assertEqual(res.status_code, status, payload)
        self.assertEqual(payload['error']['code'], code, payload)
        self.assertTrue(payload['error']['request_id'])
        return payload

    def device_token(self):
        if not self.dev.install_id:
            res, p = self.call('POST', '/license/activate', self.dev.activation_body(),
                               serial=self.serial)
            self.assertEqual(res.status_code, 200, p)
            self.dev.install_id = p['device_id']
        _r, c = self.call('POST', '/devices/auth/challenge', {'device_id': self.dev.install_id})
        _r, t = self.call('POST', '/devices/auth/token', {
            'device_id': self.dev.install_id, 'nonce': c['nonce'],
            'signature': self.dev.sign(c['nonce'])})
        return t['access_token']

    def make_user(self, login='rahim'):
        user = self.env['secure.guard.browser.user'].create(
            {'login': login, 'name': login.title(), 'company_id': self.company.id})
        action = user.action_activate()
        temp = self.env[action['res_model']].browse(action['res_id']).secret_text
        device = self.env['secure.guard.license.device'].search(
            [('license_id.company_id', '=', self.company.id)], limit=1)
        self.env['secure.guard.browser.access'].create({'user_id': user.id, 'device_id': device.id})
        return user, temp

    def sign_in(self, login='rahim'):
        user, temp = self.make_user(login)
        bearer = self.device_token()
        res, p = self.call('POST', '/browser/auth/login', {'user_id': login, 'password': temp},
                           bearer=bearer)
        self.assertEqual((res.status_code, p['status']), (200, 'password_change_required'))
        res, p = self.call('POST', '/browser/auth/password/change', {
            'change_ticket': p['change_ticket'], 'new_password': GOOD_PASSWORD}, bearer=bearer)
        self.assertEqual((res.status_code, p['status']), (200, 'ok'), p)
        return user, p['session'], bearer

    # ---------------------------------------------------------------- tests
    def test_login_requires_device_token_and_tenant(self):
        body = {'user_id': 'x', 'password': 'y'}
        self.err(self.call('POST', '/browser/auth/login', body), 401, 'sg.device.auth_failed')
        self.err(self.call('POST', '/browser/auth/login', body, bearer='junk'), 401,
                 'sg.device.auth_failed')
        self.err(self.call('POST', '/browser/auth/login', body, tenant='nobody',
                           bearer=self.device_token()), 401, 'sg.device.auth_failed')

    def test_full_first_login_over_http(self):
        user, sess, _bearer = self.sign_in()
        self.assertTrue(sess['access_token'].startswith('sgu1a_'))
        res, p = self.call('GET', '/browser/config', bearer=sess['access_token'])
        self.assertEqual((res.status_code, p['erp_url']), (200, 'https://erp.example.test/web'))
        res, p = self.call('GET', '/browser/session/status', bearer=sess['access_token'])
        self.assertEqual((res.status_code, p['state']), (200, 'active'))
        res, p = self.call('POST', '/browser/session/heartbeat', bearer=sess['access_token'])
        self.assertEqual(res.status_code, 200)

    def test_unknown_user_and_wrong_password_are_identical_401(self):
        self.make_user()
        bearer = self.device_token()
        a = self.err(self.call('POST', '/browser/auth/login',
                               {'user_id': 'rahim', 'password': 'Wrong-Password-1'}, bearer=bearer),
                     401, 'sg.auth.invalid_credentials')
        b = self.err(self.call('POST', '/browser/auth/login',
                               {'user_id': 'nobody', 'password': 'Wrong-Password-1'}, bearer=bearer),
                     401, 'sg.auth.invalid_credentials')
        self.assertEqual(a['error']['message'], b['error']['message'])

    def test_lockout_returns_423_with_retry_after(self):
        self.make_user()
        bearer = self.device_token()
        for _i in range(2):
            self.call('POST', '/browser/auth/login', {'user_id': 'rahim', 'password': 'Bad-Password-1'},
                      bearer=bearer)
        res, p = self.call('POST', '/browser/auth/login',
                           {'user_id': 'rahim', 'password': 'Bad-Password-1'}, bearer=bearer)
        self.err((res, p), 423, 'sg.auth.locked')
        self.assertTrue(res.headers.get('Retry-After'))
        self.assertTrue(p['error']['retry_after_seconds'] > 0)

    def test_suspended_user_cannot_log_in_over_http(self):
        user, sess, bearer = self.sign_in()
        user.action_suspend(reason='test')
        res, p = self.call('POST', '/browser/auth/login',
                           {'user_id': 'rahim', 'password': GOOD_PASSWORD}, bearer=bearer)
        payload = self.err((res, p), 403, 'sg.auth.disabled')
        self.assertEqual(payload['error']['details']['reason'], 'suspended')

    def test_revoked_session_is_refused_by_every_protected_endpoint(self):
        user, sess, bearer = self.sign_in()
        tok = sess['access_token']
        self.assertEqual(self.call('GET', '/browser/config', bearer=tok)[0].status_code, 200)
        self.env['secure.guard.browser.session'].sudo().search(
            [('user_id', '=', user.id), ('state', '=', 'active')]).action_revoke()
        for method, path in (('GET', '/browser/config'), ('GET', '/browser/session/status'),
                             ('POST', '/browser/session/heartbeat')):
            p = self.err(self.call(method, path, bearer=tok), 401, 'sg.auth.session_invalid')
            self.assertEqual(p['error']['details']['reason'], 'revoked', path)
        self.err(self.call('POST', '/browser/auth/refresh', {'refresh_token': sess['refresh_token']},
                           bearer=bearer), 401, 'sg.auth.session_invalid')

    def test_refresh_over_http_rotates_tokens(self):
        user, sess, bearer = self.sign_in()
        res, p = self.call('POST', '/browser/auth/refresh', {'refresh_token': sess['refresh_token']},
                           bearer=bearer)
        self.assertEqual(res.status_code, 200, p)
        self.assertNotEqual(p['session']['refresh_token'], sess['refresh_token'])
        self.err(self.call('GET', '/browser/config', bearer=sess['access_token']), 401,
                 'sg.auth.session_invalid')
        self.assertEqual(self.call('GET', '/browser/config', bearer=p['session']['access_token'])[0].status_code, 200)

    def test_logout_then_token_is_dead(self):
        user, sess, _b = self.sign_in()
        res, p = self.call('POST', '/browser/auth/logout', bearer=sess['access_token'])
        self.assertEqual((res.status_code, p), (200, {}))
        self.err(self.call('GET', '/browser/config', bearer=sess['access_token']), 401,
                 'sg.auth.session_invalid')
        self.assertEqual(self.call('POST', '/browser/auth/logout', bearer='garbage')[0].status_code, 200)

    def test_forgot_password_is_202_for_everyone(self):
        self.make_user()
        bearer = self.device_token()
        for who in ('rahim', 'nobody'):
            res, p = self.call('POST', '/browser/auth/password/forgot', {'user_id': who}, bearer=bearer)
            self.assertEqual((res.status_code, p), (202, {'cooldown_seconds': 60}))

    def test_user_token_is_not_a_device_token(self):
        user, sess, _b = self.sign_in()
        self.err(self.call('POST', '/browser/auth/login', {'user_id': 'a', 'password': 'b'},
                           bearer=sess['access_token']), 401, 'sg.device.auth_failed')
        self.err(self.call('GET', '/license/lease', bearer=sess['access_token']), 401,
                 'sg.device.auth_failed')

    def test_licence_routes_still_work(self):
        res, p = self.call('GET', '/health', tenant=None)
        self.assertEqual((res.status_code, p), (200, {'status': 'ok'}))
        res, p = self.call('GET', '/meta/server')
        self.assertEqual(p['api_versions'], ['v1'])
