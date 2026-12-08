# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from ..models.errors import SGError
from ..models.license import utc_today
from .common import FakeDevice, SGCommon


@tagged('post_install', '-at_install')
class TestService(SGCommon):

    def code(self, fn, *a, **k):
        return self.sg_error(fn, *a, **k).code

    # ---- activation
    def test_first_activation_starts_term_and_returns_signed_lease(self):
        lic, serial = self.make_license()
        self.assertEqual(lic.state, 'draft')
        dev, res = self.activate(serial)
        lic.invalidate_recordset()
        self.assertEqual(lic.state, 'active')
        self.assertEqual(lic.starts_on, utc_today())
        self.assertEqual(set(res), {'device_id', 'tenant_slug', 'tenant_public_key', 'lease'})
        self.assertEqual(res['tenant_slug'], 'acme-test')
        body = res['lease']['body']
        self.assertEqual(body['device_id'], res['device_id'])
        self.assertEqual(body['version'], 1)
        self.assertEqual(body['valid_until'], '%sT23:59:59Z' % lic.expires_on)
        self.assertEqual(body['grace_until'][:10], str(lic.expires_on + timedelta(days=14)))
        self.assertEqual(len(lic.activation_ids), 1)
        self.assertEqual(lic.device_ids.name, dev.name)
        events = lic.log_ids.mapped('event')
        self.assertIn('activated', events)
        self.assertIn('device_activated', events)

    def test_input_validation(self):
        _lic, serial = self.make_license(start=True)
        base = FakeDevice().activation_body()
        for over in ({'product': 'toaster'}, {'fingerprint': 'short'}, {'fingerprint': 'G' * 64},
                     {'public_key': 'AAAA'}, {'device_name': ''}, {'device_name': 'x' * 200},
                     {'device_name': 'bad\x00name'}, {'app_version': 'a b'}):
            body = dict(base, **over)
            self.assertEqual(self.code(self.svc.activate, self.company, serial, body, '192.0.2.11'),
                             'sg.request.invalid', over)

    def test_bad_serial_never_distinguishes_reason(self):
        lic, serial = self.make_license(start=True)
        body = FakeDevice().activation_body()
        for bad in ('', 'garbage', serial[:-4] + 'ZZZZ', None):
            self.assertEqual(self.code(self.svc.activate, self.company, bad, body, '192.0.2.11'),
                             'sg.license.invalid')

    def test_serial_is_forgiving_about_case_and_hyphens(self):
        lic, serial = self.make_license(start=True)
        dev, _res = self.activate(' ' + serial.lower().replace('-', '') + ' ')
        self.assertEqual(lic.activation_ids.device_id.name, dev.name)

    def test_state_gates(self):
        for action, code in (('action_suspend', 'sg.license.suspended'),
                             ('action_revoke', 'sg.license.revoked')):
            lic, serial = self.make_license(start=True)
            getattr(lic, action)()
            self.assertEqual(self.code(self.activate, serial), code)
            # the denial is logged even though the request failed
            self.assertIn('activation_denied', self.events(lic))
        lic, serial = self.make_license(start=True)
        lic.sudo().write({'starts_on': utc_today() - timedelta(days=9),
                          'expires_on': utc_today() - timedelta(days=1)})
        self.assertEqual(self.code(self.activate, serial), 'sg.license.expired')

    # ---- limits
    def test_device_browser_agent_limits(self):
        lic, serial = self.make_license(start=True, max_devices=2, max_browser=2, max_agent=1)
        d1, _r = self.activate(serial, FakeDevice('a'))
        # browser + agent on the SAME machine = one device seat
        d1a = FakeDevice('a', product='agent')
        d1a.fingerprint = d1.fingerprint
        self.activate(serial, d1a)
        self.assertEqual(lic.used_devices, 1)
        self.assertEqual((lic.used_browser, lic.used_agent), (1, 1))
        self.activate(serial, FakeDevice('b'))
        self.assertEqual(lic.used_devices, 2)
        # third device: device limit
        c = self.code(self.activate, serial, FakeDevice('c'))
        self.assertEqual(c, 'sg.license.limit_reached')
        # agent limit (1) hit even though a device seat exists for a known machine
        d2 = FakeDevice('b', product='agent')
        d2.fingerprint = hashlib_fp('b')
        exc = self.sg_error(self.activate, serial, d2)
        self.assertEqual(exc.details, {'limit': 'agent'})
        self.assertIn('limit_reached', self.events(lic))

    def test_zero_agent_limit_blocks_agents(self):
        _lic, serial = self.make_license(start=True, max_agent=0)
        self.assertEqual(self.code(self.activate, serial, FakeDevice(product='agent')),
                         'sg.license.limit_reached')
        self.activate(serial, FakeDevice('ok'))     # browser still fine

    def test_reinstall_reuses_seat_and_keeps_history(self):
        lic, serial = self.make_license(start=True, max_devices=1, max_browser=1)
        dev, first = self.activate(serial, FakeDevice('pc'))
        again = FakeDevice('pc')                        # same machine, fresh key (reinstall)
        _d, second = self.activate(serial, again)
        self.assertNotEqual(first['device_id'], second['device_id'])
        self.assertEqual(len(lic.device_ids), 1)
        acts = lic.activation_ids.sorted('id')
        self.assertEqual(acts.mapped('state'), ['deactivated', 'active'])
        self.assertIn('device_reactivated', lic.log_ids.mapped('event'))
        # the old install can no longer authenticate
        self.assertEqual(self.code(self.svc.auth_token, self.company, {
            'device_id': first['device_id'], 'nonce': 'x', 'signature': 'y'}, '192.0.2.11'),
            'sg.device.auth_failed')

    def test_db_allows_only_one_active_activation_per_device_product(self):
        lic, serial = self.make_license(start=True)
        self.activate(serial)
        act = lic.activation_ids
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env['secure.guard.license.activation'].sudo().create({
                'install_id': 'f' * 32, 'license_id': lic.id, 'device_id': act.device_id.id,
                'product': act.product, 'state': 'active'})

    # ---- device auth
    def token_for(self, dev):
        n = self.svc.auth_challenge(self.company, dev.install_id, '192.0.2.22')['nonce']
        return self.svc.auth_token(self.company, {'device_id': dev.install_id, 'nonce': n,
                                                  'signature': dev.sign(n)}, '192.0.2.22')

    def test_challenge_response_and_replay(self):
        _lic, serial = self.make_license(start=True)
        dev, _r = self.activate(serial)
        n = self.svc.auth_challenge(self.company, dev.install_id, '192.0.2.22')['nonce']
        body = {'device_id': dev.install_id, 'nonce': n, 'signature': dev.sign(n)}
        tok = self.svc.auth_token(self.company, body, '192.0.2.22')
        self.assertEqual(tok['expires_in'], 900)
        self.assertEqual(self.code(self.svc.auth_token, self.company, body, '192.0.2.22'),
                         'sg.device.auth_failed')                 # replay
        act = self.svc.authenticate(self.company, 'Bearer ' + tok['access_token'])
        self.assertEqual(act.install_id, dev.install_id)

    def test_wrong_key_wrong_nonce_unknown_device(self):
        _lic, serial = self.make_license(start=True)
        dev, _r = self.activate(serial)
        n = self.svc.auth_challenge(self.company, dev.install_id, '192.0.2.22')['nonce']
        thief = FakeDevice()
        self.assertEqual(self.code(self.svc.auth_token, self.company, {
            'device_id': dev.install_id, 'nonce': n, 'signature': thief.sign(n)}, '192.0.2.22'),
            'sg.device.auth_failed')
        # the failed attempt burned the nonce: the right signature no longer works either
        self.assertEqual(self.code(self.svc.auth_token, self.company, {
            'device_id': dev.install_id, 'nonce': n, 'signature': dev.sign(n)}, '192.0.2.22'),
            'sg.device.auth_failed')
        ghost = 'e' * 32
        out = self.svc.auth_challenge(self.company, ghost, '192.0.2.22')      # no enumeration
        self.assertIn('nonce', out)
        self.assertEqual(self.code(self.svc.auth_token, self.company, {
            'device_id': ghost, 'nonce': out['nonce'], 'signature': thief.sign(out['nonce'])},
            '192.0.2.22'), 'sg.device.auth_failed')

    def test_expired_nonce_rejected(self):
        _lic, serial = self.make_license(start=True)
        dev, _r = self.activate(serial)
        n = self.svc.auth_challenge(self.company, dev.install_id, '192.0.2.22')['nonce']
        self.env.cr.execute("UPDATE secure_guard_license_activation SET auth_nonce_expires = "
                            "now() at time zone 'utc' - interval '1 second'")
        self.assertEqual(self.code(self.svc.auth_token, self.company, {
            'device_id': dev.install_id, 'nonce': n, 'signature': dev.sign(n)}, '192.0.2.22'),
            'sg.device.auth_failed')

    def test_token_is_tenant_bound_and_unforgeable(self):
        _lic, serial = self.make_license(start=True)
        dev, _r = self.activate(serial)
        tok = self.token_for(dev)['access_token']
        self.company2._sg_ensure_signing_key()
        self.assertEqual(self.code(self.svc.authenticate, self.company2, 'Bearer ' + tok),
                         'sg.tenant.mismatch')
        p, b, s = tok.split('.')
        self.assertEqual(self.code(self.svc.authenticate, self.company,
                                   'Bearer %s.%s.%s' % (p, b[:-3] + 'AAA', s)), 'sg.device.auth_failed')
        for bad in (None, '', 'Bearer ', 'Basic abc', 'Bearer junk'):
            self.assertEqual(self.code(self.svc.authenticate, self.company, bad), 'sg.device.auth_failed')

    # ---- lease / status / revocation behaviour
    def test_lease_versions_increase_and_state_errors(self):
        lic, serial = self.make_license(start=True)
        dev, first = self.activate(serial)
        act = self.svc.authenticate(self.company, 'Bearer ' + self.token_for(dev)['access_token'])
        v2 = self.svc.lease(act, '192.0.2.33')['lease']['body']['version']
        v3 = self.svc.lease(act, '192.0.2.33')['lease']['body']['version']
        self.assertEqual((first['lease']['body']['version'], v2, v3), (1, 2, 3))
        lic.action_suspend(reason='x')
        self.assertEqual(self.code(self.svc.lease, act, '192.0.2.33'), 'sg.license.suspended')
        lic.action_resume()
        lic.action_revoke(reason='x')
        act.invalidate_recordset()
        self.assertEqual(act.state, 'revoked')
        self.assertEqual(self.code(self.svc.lease, act, '192.0.2.33'), 'sg.license.revoked')
        # a revoked device may still read status (that is how it learns) but nothing else
        tok = self.token_for(dev)['access_token']
        self.assertEqual(self.svc.status(self.svc.authenticate(self.company, 'Bearer ' + tok,
                                                               allow_revoked=True), None, '1')
                         ['license']['state'], 'revoked')
        self.assertEqual(self.code(self.svc.authenticate, self.company, 'Bearer ' + tok),
                         'sg.device.auth_failed')

    def test_status_never_contains_secrets(self):
        lic, serial = self.make_license(start=True)
        dev, _r = self.activate(serial)
        act = lic.activation_ids
        out = self.svc.status(act, dev.fingerprint, '192.0.2.11')
        flat = str(out)
        for secret in (serial, serial.replace('-', ''), lic.sudo().serial_hash,
                       act.sudo().public_key):
            self.assertNotIn(secret, flat)
        self.assertEqual(out['limits']['devices'], {'used': 1, 'max': 25})

    def test_fingerprint_verification(self):
        lic, serial = self.make_license(start=True)
        dev, _r = self.activate(serial)
        act = lic.activation_ids
        self.svc.status(act, dev.fingerprint, '192.0.2.11')
        other = FakeDevice('thief').fingerprint
        self.assertEqual(self.code(self.svc.status, act, other, '192.0.2.11'),
                         'sg.device.fingerprint_mismatch')
        self.assertEqual(self.code(self.svc.status, act, 'nothex', '192.0.2.11'), 'sg.request.invalid')
        self.assertEqual(self.code(self.svc.register_device, act, {'fingerprint': other,
                                                                   'device_name': 'x'}, '192.0.2.11'),
                         'sg.device.fingerprint_mismatch')
        self.assertIn('fingerprint_mismatch', self.events(lic))
        out = self.svc.register_device(act, {'fingerprint': dev.fingerprint, 'device_name': 'Renamed',
                                             'os': 'macOS', 'os_version': '14.5'}, '192.0.2.99')
        self.assertEqual(out['device']['name'], 'Renamed')
        self.assertEqual(act.device_id.last_public_ip, '192.0.2.99')

    def test_validate_serial_preview_does_not_consume_seats(self):
        lic, serial = self.make_license(start=True, max_devices=2)
        out = self.svc.validate_serial(self.company, serial, {'product': 'browser'}, '192.0.2.11')
        self.assertTrue(out['valid'])
        self.assertEqual(out['available']['devices'], 2)
        self.assertEqual(len(lic.activation_ids), 0)
        dev, _r = self.activate(serial)
        out = self.svc.validate_serial(self.company, serial, {'fingerprint': dev.fingerprint}, '192.0.2.11')
        self.assertEqual((out['available']['devices'], out['already_activated']), (1, True))
        lic.action_suspend()
        out = self.svc.validate_serial(self.company, serial, {}, '192.0.2.11')
        self.assertEqual((out['valid'], out['state']), (False, 'suspended'))

    def test_renewal_verification(self):
        lic, serial = self.make_license(start=True)
        dev, res = self.activate(serial)
        act = lic.activation_ids
        known = res['lease']['body']['valid_until']
        out = self.svc.renewal_verify(act, {'known_valid_until': known}, '192.0.2.11')
        self.assertFalse(out['renewed'])
        self.assertNotIn('lease', out)
        lic.action_renew(days=30)
        out = self.svc.renewal_verify(act, {'known_valid_until': known}, '192.0.2.11')
        self.assertTrue(out['renewed'])
        self.assertGreater(out['lease']['body']['valid_until'], known)
        self.assertEqual(self.code(self.svc.renewal_verify, act, {'known_valid_until': 'tomorrow'}, '1'),
                         'sg.request.invalid')

    def test_deactivate_frees_seat(self):
        lic, serial = self.make_license(start=True, max_devices=1)
        dev, _r = self.activate(serial, FakeDevice('one'))
        self.assertEqual(self.code(self.activate, serial, FakeDevice('two')),
                         'sg.license.limit_reached')
        self.svc.deactivate(lic.activation_ids, '192.0.2.11')
        self.assertEqual(lic.used_devices, 0)
        self.assertEqual(lic.device_ids.state, 'inactive')
        self.activate(serial, FakeDevice('two'))
        self.assertEqual(len(lic.activation_ids), 2)            # history kept
        self.svc.deactivate(lic.activation_ids.filtered(lambda a: a.state == 'deactivated'), '1')  # idempotent

    def test_manager_can_free_seat_and_viewer_cannot(self):
        lic, serial = self.make_license(start=True)
        self.activate(serial)
        act = lic.activation_ids
        with self.assertRaises(AccessError):
            act.with_user(self.viewer).action_deactivate()
        act.with_user(self.manager).action_deactivate()
        self.assertEqual(act.state, 'deactivated')

    def test_device_assignment(self):
        lic, serial = self.make_license(start=True)
        self.activate(serial)
        dev = lic.device_ids
        emp = self.env['hr.employee'].create({'name': 'Rahim', 'company_id': self.company.id})
        with self.assertRaises(AccessError):
            dev.with_user(self.viewer).write({'employee_id': emp.id})
        dev.with_user(self.manager).write({'employee_id': emp.id})
        self.assertEqual((dev.employee_id, dev.assigned_by), (emp, self.manager))
        self.assertTrue(dev.assigned_on)
        self.assertIn('device_assigned', lic.log_ids.mapped('event'))
        self.assertTrue(self.svc.status(lic.activation_ids, None, '1')['device']['assigned'])

    def test_admin_revoke_service(self):
        lic, serial = self.make_license(start=True)
        self.activate(serial)
        key = self.env['res.users.apikeys'].with_user(self.manager)._generate('rpc', 'test')
        out = self.svc.admin_revoke(self.company, key, {'license_id': lic.public_id,
                                                        'reason': 'stolen'}, '192.0.2.55')
        self.assertEqual((out['state'], out['revoked_activations']), ('revoked', 1))
        entry = lic.log_ids.filtered(lambda l: l.event == 'revoked' and l.actor_type == 'api')
        self.assertEqual(entry.actor_user_id, self.manager)
        # not allowed: viewer key, other-company manager key, junk
        vk = self.env['res.users.apikeys'].with_user(self.viewer)._generate('rpc', 'v')
        mk2 = self.env['res.users.apikeys'].with_user(self.manager2)._generate('rpc', 'm2')
        lic2, _s = self.make_license(start=True)
        for k in (vk, mk2):
            self.assertEqual(self.code(self.svc.admin_revoke, self.company, k,
                                       {'license_id': lic2.public_id}, '192.0.2.55'), 'sg.auth.forbidden')
        self.assertEqual(self.code(self.svc.admin_revoke, self.company, 'x' * 40,
                                   {'license_id': lic2.public_id}, '192.0.2.55'), 'sg.auth.invalid_api_key')
        self.assertEqual(lic2.state, 'active')

    def test_rate_limit_on_failed_activations(self):
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_license.rl.activate_fail_ip', '3/600')
        body = FakeDevice().activation_body()
        for _i in range(3):
            self.assertEqual(self.code(self.svc.activate, self.company, 'nope', body, '192.0.2.77'),
                             'sg.license.invalid')
        exc = self.sg_error(self.svc.activate, self.company, 'nope', body, '192.0.2.77')
        self.assertEqual((exc.code, exc.status), ('sg.rate_limited', 429))
        self.assertGreater(exc.retry_after, 0)
        # another IP is unaffected
        self.assertEqual(self.code(self.svc.activate, self.company, 'nope', body, '192.0.2.78'),
                         'sg.license.invalid')


def hashlib_fp(label):
    return FakeDevice(label).fingerprint
