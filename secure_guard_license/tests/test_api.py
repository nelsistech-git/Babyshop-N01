# -*- coding: utf-8 -*-
"""End-to-end tests of the REST API over real HTTP (werkzeug server started by HttpCase)."""
import base64
import json
import os
from datetime import timedelta
from unittest.mock import patch

from odoo.tests.common import HttpCase, new_test_user, tagged

from ..models import crypto
from ..models.license import utc_today
from .common import ENV_KEYS, MANAGER_GROUPS, VIEWER_GROUPS, FakeDevice

BASE = '/sg/api/v1'
FORBIDDEN_KEYS = ('serial_hash', 'private', 'signing_private', 'fingerprint_hash', 'password')


@tagged('post_install', '-at_install')
class TestLicenseApi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        patcher = patch.dict(os.environ, ENV_KEYS)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.env.cr.execute('DELETE FROM secure_guard_license_throttle')
        cls.company = cls.env.company
        cls.company.sg_tenant_slug = 'acme-test'
        cls.company2 = cls.env['res.company'].create({'name': 'Other Co', 'sg_tenant_slug': 'other-co'})
        cls.env['ir.config_parameter'].sudo().set_param('secure_guard_license.allow_insecure_http', '1')
        cls.manager = new_test_user(cls.env, login='api_mgr', groups=MANAGER_GROUPS,
                                    company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.viewer = new_test_user(cls.env, login='api_view', groups=VIEWER_GROUPS,
                                   company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.manager2 = new_test_user(cls.env, login='api_mgr2', groups=MANAGER_GROUPS,
                                     company_id=cls.company2.id, company_ids=[(6, 0, cls.company2.ids)])
        cls.plan = cls.env.ref('secure_guard_license.plan_annual')

    # ---------------------------------------------------------------- helpers
    def new_license(self, company=None, start=True, **vals):
        lic, serial = self.env['secure.guard.license'].generate([dict(
            vals, company_id=(company or self.company).id, plan_id=self.plan.id)])[0]
        if start:
            lic.action_activate()
        return lic, serial

    def call(self, method, path, body=None, tenant='acme-test', serial=None, bearer=None,
             headers=None, raw=None, ctype='application/json'):
        h = dict(headers or {})
        if tenant:
            h['X-SG-Tenant'] = tenant
        if serial:
            h['X-SG-License'] = serial
        if bearer:
            h['Authorization'] = 'Bearer ' + bearer
        data = None
        if method == 'POST':
            h['Content-Type'] = ctype
            data = raw if raw is not None else json.dumps(body or {}).encode()
        res = self.url_open(BASE + path, data=data, headers=h)
        try:
            payload = res.json()
        except ValueError:
            payload = None
        self.assertNotIn('Traceback', res.text)
        for secret in FORBIDDEN_KEYS:
            self.assertNotIn('"%s"' % secret, res.text, 'response leaked %s' % secret)
        if serial:
            self.assertNotIn(serial, res.text)
        return res, payload

    def err(self, res, payload, status, code):
        self.assertEqual(res.status_code, status, payload)
        self.assertEqual(payload['error']['code'], code, payload)
        self.assertTrue(payload['error']['request_id'])

    def activate(self, serial, dev=None, tenant='acme-test'):
        dev = dev or FakeDevice()
        res, p = self.call('POST', '/license/activate', dev.activation_body(), tenant=tenant, serial=serial)
        self.assertEqual(res.status_code, 200, p)
        dev.install_id, dev.lease_pub = p['device_id'], p['tenant_public_key']
        return dev, p

    def token(self, dev, tenant='acme-test'):
        res, c = self.call('POST', '/devices/auth/challenge', {'device_id': dev.install_id}, tenant=tenant)
        self.assertEqual(res.status_code, 200, c)
        res, t = self.call('POST', '/devices/auth/token', {
            'device_id': dev.install_id, 'nonce': c['nonce'], 'signature': dev.sign(c['nonce'])},
            tenant=tenant)
        self.assertEqual(res.status_code, 200, t)
        return t['access_token']

    def assert_lease_valid(self, lease, pub, dev, **expect):
        self.assertTrue(crypto.verify_bytes(
            pub, crypto.canonical_json(lease['body']).encode(), lease['signature']))
        self.assertEqual(lease['key_id'], crypto.key_id_for(pub))
        self.assertEqual(lease['body']['device_id'], dev.install_id)
        for k, v in expect.items():
            self.assertEqual(lease['body'][k], v)

    # ---------------------------------------------------------------- meta / transport
    def test_health_and_meta(self):
        res, p = self.call('GET', '/health', tenant=None)
        self.assertEqual((res.status_code, p), (200, {'status': 'ok'}))
        res, p = self.call('GET', '/meta/server')
        self.assertEqual(res.status_code, 200)
        self.assertEqual((p['api_versions'], p['tenant_slug']), (['v1'], 'acme-test'))
        self.err(*self.call('GET', '/meta/server', tenant='nobody'), 404, 'sg.tenant.unknown')
        self.err(*self.call('GET', '/meta/server', tenant=None), 404, 'sg.tenant.unknown')
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_license.min_client_browser', '1.2.0')
        self.assertEqual(self.call('GET', '/meta/server')[1]['min_client_versions'], {'browser': '1.2.0'})

    def test_security_headers_on_every_response(self):
        res, _p = self.call('GET', '/health', tenant=None)
        self.assertEqual(res.headers['Cache-Control'], 'no-store')
        self.assertEqual(res.headers['X-Content-Type-Options'], 'nosniff')
        self.assertIn('max-age', res.headers['Strict-Transport-Security'])
        self.assertTrue(res.headers['X-Request-Id'])
        self.assertNotIn('Set-Cookie', res.headers)

    def test_https_is_required(self):
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_license.allow_insecure_http', '0')
        self.err(*self.call('GET', '/meta/server'), 400, 'sg.transport.https_required')
        _l, serial = self.new_license()
        self.err(*self.call('POST', '/license/activate', FakeDevice().activation_body(), serial=serial),
                 400, 'sg.transport.https_required')

    def test_body_validation(self):
        _l, serial = self.new_license()
        self.err(*self.call('POST', '/license/activate', raw=b'{not json', serial=serial), 400, 'sg.request.invalid')
        self.err(*self.call('POST', '/license/activate', raw=b'[1,2]', serial=serial), 400, 'sg.request.invalid')
        self.err(*self.call('POST', '/license/activate', raw=b'x' * 20000, serial=serial), 413, 'sg.request.too_large')
        self.err(*self.call('POST', '/license/activate', raw=b'{}', serial=serial, ctype='text/plain'),
                 415, 'sg.request.invalid')
        self.err(*self.call('POST', '/license/activate', {}, serial=serial), 400, 'sg.request.invalid')
        res = self.url_open(BASE + '/license/activate', headers={'X-SG-Tenant': 'acme-test'})  # GET not allowed
        self.assertIn(res.status_code, (404, 405))

    def test_missing_server_secret_fails_closed_without_leaking(self):
        _l, serial = self.new_license()
        with patch.dict(os.environ, {'SG_LICENSE_HMAC_KEY': ''}):
            res, p = self.call('POST', '/license/activate', FakeDevice().activation_body(), serial=serial)
        self.err(res, p, 503, 'sg.server.misconfigured')
        self.assertNotIn('SG_LICENSE_HMAC_KEY', res.text)

    # ---------------------------------------------------------------- happy path
    def test_full_lifecycle(self):
        lic, serial = self.new_license(start=False)
        # 1. validate (no seat consumed)
        res, v = self.call('POST', '/license/validate', {'product': 'browser'}, serial=serial)
        self.assertEqual(res.status_code, 200)
        self.assertEqual((v['valid'], v['state'], v['available']['devices']), (True, 'draft', 25))
        # 2. activate
        dev, act = self.activate(serial)
        self.assertEqual(set(act), {'device_id', 'tenant_slug', 'tenant_public_key', 'lease'})
        pub = act['tenant_public_key']
        self.assert_lease_valid(act['lease'], pub, dev, tenant='acme-test', product='browser',
                                license_type='annual', version=1)
        lic.invalidate_recordset()
        self.assertEqual(lic.state, 'active')
        # 3. device token -> status / lease
        bearer = self.token(dev)
        res, st = self.call('GET', '/license/status', bearer=bearer, headers={'X-SG-Fingerprint': dev.fingerprint})
        self.assertEqual(res.status_code, 200)
        self.assertEqual((st['license']['state'], st['limits']['devices']['used']), ('active', 1))
        res, ls = self.call('GET', '/license/lease', bearer=bearer)
        self.assertEqual(res.status_code, 200)
        self.assert_lease_valid(ls['lease'], pub, dev, version=2)
        # 4. device registration (fingerprint verification)
        res, reg = self.call('POST', '/license/devices/register', {
            'fingerprint': dev.fingerprint, 'device_name': 'Front-desk PC', 'os': 'Windows 11'}, bearer=bearer)
        self.assertEqual((res.status_code, reg['device']['name']), (200, 'Front-desk PC'))
        # 5. renewal verification
        known = ls['lease']['body']['valid_until']
        res, rn = self.call('POST', '/license/renewal/verify', {'known_valid_until': known}, bearer=bearer)
        self.assertEqual((res.status_code, rn['renewed']), (200, False))
        lic.action_renew(days=60)
        res, rn = self.call('POST', '/license/renewal/verify', {'known_valid_until': known}, bearer=bearer)
        self.assertTrue(rn['renewed'])
        self.assert_lease_valid(rn['lease'], pub, dev)
        self.assertGreater(rn['lease']['body']['valid_until'], known)
        # 6. deactivate -> seat freed, device can no longer authenticate
        res, d = self.call('POST', '/license/deactivate', bearer=bearer)
        self.assertEqual((res.status_code, d), (200, {}))
        self.err(*self.call('GET', '/license/lease', bearer=bearer), 401, 'sg.device.auth_failed')
        res, c = self.call('POST', '/devices/auth/challenge', {'device_id': dev.install_id})
        res, t = self.call('POST', '/devices/auth/token', {
            'device_id': dev.install_id, 'nonce': c['nonce'], 'signature': dev.sign(c['nonce'])})
        self.err(res, t, 401, 'sg.device.auth_failed')
        # 7. history retained; re-activation allowed
        dev2, _a = self.activate(serial, FakeDevice('again'))
        lic.invalidate_recordset()
        self.assertEqual(len(lic.activation_ids), 2)
        self.assertEqual(sorted(lic.activation_ids.mapped('state')), ['active', 'deactivated'])

    def test_activate_response_matches_phase02_client_contract(self):
        lic, serial = self.new_license(start=False)
        dev, p = self.activate(serial)
        body = p['lease']['body']
        self.assertEqual(set(body), {'tenant', 'device_id', 'product', 'license_type', 'issued_at',
                                     'valid_until', 'grace_until', 'version'})
        for k in ('issued_at', 'valid_until', 'grace_until'):
            self.assertRegex(body[k], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertLess(body['valid_until'], body['grace_until'])
        self.assertEqual(set(p['lease']), {'key_id', 'signature', 'body'})
        res, t = self.call('POST', '/devices/auth/token', {'device_id': 'a' * 32, 'nonce': 'n', 'signature': 's'})
        self.assertEqual(t['error']['code'], 'sg.device.auth_failed')

    # ---------------------------------------------------------------- failures
    def test_invalid_serial_is_uniform_and_tenant_scoped(self):
        _l, serial = self.new_license()
        body = FakeDevice().activation_body()
        r1 = self.call('POST', '/license/activate', body, serial='NOT-A-KEY')
        r2 = self.call('POST', '/license/activate', body, serial=serial[:-4] + 'ZZZZ')
        r3 = self.call('POST', '/license/activate', body, serial=serial, tenant='other-co')  # real key, wrong tenant
        r4 = self.call('POST', '/license/activate', body, serial=serial, tenant='ghost-co')
        r5 = self.call('POST', '/license/activate', body)                                    # no key at all
        for res, p in (r1, r2, r3, r4, r5):
            self.err(res, p, 401, 'sg.license.invalid')
        self.assertEqual({p['error']['message'] for _r, p in (r1, r2, r3, r4, r5)},
                         {'The licence key was not recognised.'})

    def test_license_state_errors(self):
        for action, code in (('action_suspend', 'sg.license.suspended'), ('action_revoke', 'sg.license.revoked')):
            lic, serial = self.new_license()
            dev, _p = self.activate(serial)
            bearer = self.token(dev)
            getattr(lic, action)()
            self.err(*self.call('POST', '/license/activate', FakeDevice().activation_body(), serial=serial), 403, code)
            self.err(*self.call('GET', '/license/lease', bearer=bearer), 403, code)
            # status stays readable so the client can show why
            res, st = self.call('GET', '/license/status', bearer=bearer)
            self.assertEqual((res.status_code, st['license']['state']), (200, code.split('.')[-1]))
        lic, serial = self.new_license()
        dev, _p = self.activate(serial)
        bearer = self.token(dev)
        lic.sudo().write({'starts_on': utc_today() - timedelta(days=9), 'expires_on': utc_today() - timedelta(days=1)})
        self.err(*self.call('GET', '/license/lease', bearer=bearer), 403, 'sg.license.expired')
        self.err(*self.call('POST', '/license/activate', FakeDevice().activation_body(), serial=serial),
                 403, 'sg.license.expired')

    def test_revoked_device_loses_everything_but_status(self):
        lic, serial = self.new_license()
        dev, _p = self.activate(serial)
        bearer = self.token(dev)
        lic.action_revoke(reason='x')
        bearer2 = self.token(dev)            # may still authenticate, to learn it was revoked
        for method, path in (('POST', '/license/devices/register'), ('POST', '/license/renewal/verify')):
            self.err(*self.call(method, path, {'fingerprint': dev.fingerprint, 'device_name': 'x'}, bearer=bearer2),
                     401, 'sg.device.auth_failed')
        self.err(*self.call('POST', '/license/renewal/verify', {}, bearer=bearer), 401, 'sg.device.auth_failed')

    def test_limit_reached_is_409(self):
        _l, serial = self.new_license(max_devices=1)
        self.activate(serial)
        res, p = self.call('POST', '/license/activate', FakeDevice('2nd').activation_body(), serial=serial)
        self.err(res, p, 409, 'sg.license.limit_reached')
        self.assertEqual(p['error']['details'], {'limit': 'devices'})

    def test_bearer_token_attacks(self):
        lic, serial = self.new_license()
        dev, _p = self.activate(serial)
        tok = self.token(dev)
        for bad in (None, 'garbage', tok[:-4] + 'AAAA'):
            self.err(*self.call('GET', '/license/lease', bearer=bad), 401, 'sg.device.auth_failed')
        # a tenant-A token presented to tenant B
        self.env['res.company'].browse(self.company2.id)._sg_ensure_signing_key()
        self.err(*self.call('GET', '/license/lease', bearer=tok, tenant='other-co'), 403, 'sg.tenant.mismatch')
        # unknown tenant on a token endpoint gives no hint
        self.err(*self.call('GET', '/license/lease', bearer=tok, tenant='ghost-co'), 401, 'sg.device.auth_failed')
        # the licence admin API key is not a device token and vice versa
        self.err(*self.call('POST', '/license/revoke', {'license_id': lic.public_id}, bearer=tok),
                 401, 'sg.auth.invalid_api_key')

    def test_nonce_replay_and_wrong_signature(self):
        _l, serial = self.new_license()
        dev, _p = self.activate(serial)
        _r, c = self.call('POST', '/devices/auth/challenge', {'device_id': dev.install_id})
        good = {'device_id': dev.install_id, 'nonce': c['nonce'], 'signature': dev.sign(c['nonce'])}
        self.assertEqual(self.call('POST', '/devices/auth/token', good)[0].status_code, 200)
        self.err(*self.call('POST', '/devices/auth/token', good), 401, 'sg.device.auth_failed')
        _r, c = self.call('POST', '/devices/auth/challenge', {'device_id': dev.install_id})
        forged = dict(good, nonce=c['nonce'], signature=FakeDevice().sign(c['nonce']))
        self.err(*self.call('POST', '/devices/auth/token', forged), 401, 'sg.device.auth_failed')
        self.err(*self.call('POST', '/devices/auth/challenge', {'device_id': 'zz'}), 400, 'sg.request.invalid')
        # unknown device: same 200 + nonce as a real one
        res, c2 = self.call('POST', '/devices/auth/challenge', {'device_id': 'c' * 32})
        self.assertEqual((res.status_code, sorted(c2)), (200, ['expires_in', 'nonce']))

    def test_fingerprint_mismatch_over_http_is_logged(self):
        lic, serial = self.new_license()
        dev, _p = self.activate(serial)
        bearer = self.token(dev)
        other = FakeDevice('thief').fingerprint
        self.err(*self.call('GET', '/license/status', bearer=bearer, headers={'X-SG-Fingerprint': other}),
                 403, 'sg.device.fingerprint_mismatch')
        self.err(*self.call('POST', '/license/devices/register', {'fingerprint': other, 'device_name': 'x'},
                            bearer=bearer), 403, 'sg.device.fingerprint_mismatch')
        lic.invalidate_recordset()
        self.assertEqual(self.env['secure.guard.license.log'].sudo().search([('license_id', '=', lic.id)]).mapped('event').count('fingerprint_mismatch'), 2)

    def test_rate_limiting_returns_429_with_retry_after(self):
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_license.rl.activate_fail_ip', '3/600')
        body = FakeDevice().activation_body()
        for _i in range(3):
            self.err(*self.call('POST', '/license/activate', body, serial='bad'), 401, 'sg.license.invalid')
        res, p = self.call('POST', '/license/activate', body, serial='bad')
        self.err(res, p, 429, 'sg.rate_limited')
        self.assertGreater(int(res.headers['Retry-After']), 0)
        self.assertGreater(p['error']['retry_after_seconds'], 0)
        # even a *valid* key is refused while the client is throttled
        _l, serial = self.new_license()
        self.err(*self.call('POST', '/license/activate', body, serial=serial), 429, 'sg.rate_limited')

    def test_validate_is_throttled_and_hides_nothing_but_the_secret_holder_sees_state(self):
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_license.rl.validate_fail_ip', '2/600')
        for _i in range(2):
            self.err(*self.call('POST', '/license/validate', {}, serial='nope'), 401, 'sg.license.invalid')
        self.err(*self.call('POST', '/license/validate', {}, serial='nope'), 429, 'sg.rate_limited')

    # ---------------------------------------------------------------- admin revocation
    def test_admin_api_revocation(self):
        lic, serial = self.new_license()
        dev, _p = self.activate(serial)
        bearer = self.token(dev)
        key = self.env['res.users.apikeys'].with_user(self.manager)._generate('rpc', 'ci')
        vkey = self.env['res.users.apikeys'].with_user(self.viewer)._generate('rpc', 'v')
        key2 = self.env['res.users.apikeys'].with_user(self.manager2)._generate('rpc', 'm2')
        req = {'license_id': lic.public_id, 'reason': 'laptop stolen'}
        self.err(*self.call('POST', '/license/revoke', req), 401, 'sg.auth.invalid_api_key')
        self.err(*self.call('POST', '/license/revoke', req, bearer='x' * 40), 401, 'sg.auth.invalid_api_key')
        self.err(*self.call('POST', '/license/revoke', req, bearer=vkey), 403, 'sg.auth.forbidden')
        self.err(*self.call('POST', '/license/revoke', req, bearer=key2), 403, 'sg.auth.forbidden')   # other company
        self.err(*self.call('POST', '/license/revoke', req, bearer=key, tenant='other-co'), 403, 'sg.auth.forbidden')
        self.err(*self.call('POST', '/license/revoke', {'license_id': 'f' * 32}, bearer=key), 404, 'sg.license.not_found')
        self.err(*self.call('POST', '/license/revoke', {'license_id': 'nothex'}, bearer=key), 400, 'sg.request.invalid')
        lic.invalidate_recordset()
        self.assertEqual(lic.state, 'active')
        res, ok = self.call('POST', '/license/revoke', req, bearer=key)
        self.assertEqual((res.status_code, ok), (200, {'license_id': lic.public_id, 'state': 'revoked',
                                                      'revoked_activations': 1}))
        res, again = self.call('POST', '/license/revoke', req, bearer=key)       # idempotent
        self.assertEqual((res.status_code, again['revoked_activations']), (200, 0))
        # effect on the installed device and on new activations
        self.err(*self.call('GET', '/license/lease', bearer=bearer), 403, 'sg.license.revoked')
        self.err(*self.call('POST', '/license/activate', FakeDevice().activation_body(), serial=serial),
                 403, 'sg.license.revoked')
        lic.invalidate_recordset()
        rev = lic.log_ids.filtered(lambda l: l.event == 'revoked' and l.actor_type == 'api')
        self.assertEqual((len(rev), rev.actor_user_id, rev.note), (1, self.manager, 'laptop stolen'))

    def test_admin_api_failures_are_throttled(self):
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_license.rl.admin_fail_ip', '2/600')
        for _i in range(2):
            self.err(*self.call('POST', '/license/revoke', {'license_id': 'f' * 32}, bearer='y' * 40),
                     401, 'sg.auth.invalid_api_key')
        self.err(*self.call('POST', '/license/revoke', {'license_id': 'f' * 32}, bearer='y' * 40),
                 429, 'sg.rate_limited')

    # ---------------------------------------------------------------- tenant isolation
    def test_two_tenants_cannot_touch_each_other(self):
        la, sa = self.new_license()
        lb, sb = self.new_license(company=self.company2)
        da, pa = self.activate(sa)
        db, pb = self.activate(sb, tenant='other-co')
        self.assertNotEqual(pa['tenant_public_key'], pb['tenant_public_key'])
        self.assertEqual((pa['tenant_slug'], pb['tenant_slug']), ('acme-test', 'other-co'))
        # leases verify only under their own tenant's key
        data = crypto.canonical_json(pa['lease']['body']).encode()
        self.assertTrue(crypto.verify_bytes(pa['tenant_public_key'], data, pa['lease']['signature']))
        self.assertFalse(crypto.verify_bytes(pb['tenant_public_key'], data, pa['lease']['signature']))
        # tenant A's device id is unknown to tenant B
        res, c = self.call('POST', '/devices/auth/challenge', {'device_id': da.install_id}, tenant='other-co')
        res, t = self.call('POST', '/devices/auth/token', {'device_id': da.install_id, 'nonce': c['nonce'],
                           'signature': da.sign(c['nonce'])}, tenant='other-co')
        self.err(res, t, 401, 'sg.device.auth_failed')
        # admin of B cannot revoke A's licence even knowing its id
        key_b = self.env['res.users.apikeys'].with_user(self.manager2)._generate('rpc', 'b')
        self.err(*self.call('POST', '/license/revoke', {'license_id': la.public_id}, bearer=key_b, tenant='other-co'),
                 404, 'sg.license.not_found')
        la.invalidate_recordset()
        self.assertEqual(la.state, 'active')
