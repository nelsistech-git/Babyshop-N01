# -*- coding: utf-8 -*-
from odoo.tests.common import tagged

from odoo.addons.secure_guard_license.models import crypto
from odoo.addons.secure_guard_license.models.errors import SGError

from .common import DeviceCommon, FakeDevice


@tagged('post_install', '-at_install')
class TestDeviceService(DeviceCommon):

    # ------------------------------------------------------------------ registration
    def test_register_is_idempotent(self):
        dev, act, first = self.agent('s-1')
        again = self.dsvc.register(self.company, act, dev.activation_body(), '203.0.113.9')
        self.assertFalse(again['created'])
        self.assertEqual(self.Device.sudo().search_count(
            [('license_device_id', '=', act.device_id.id)]), 1)

    def test_browser_installation_cannot_use_agent_endpoints(self):
        bdev = FakeDevice('b-1', product='browser')
        self.activate(self.serial, bdev)
        act = self.env['secure.guard.license.activation'].sudo().search(
            [('install_id', '=', bdev.install_id)])
        for call in (lambda: self.dsvc.register(self.company, act, bdev.activation_body(), '192.0.2.1'),
                     lambda: self.dsvc.me(self.company, act, {}, '192.0.2.1'),
                     lambda: self.dsvc.heartbeat(self.company, act, {}, '192.0.2.1')):
            self.assertEqual(self.sg_error(call).code, 'sg.device.wrong_product')

    def test_fingerprint_must_match_the_activated_device(self):
        dev, act, _r = self.agent('s-2', register=False)
        body = dev.activation_body(fingerprint='f' * 64)
        err = self.sg_error(lambda: self.dsvc.register(self.company, act, body, '192.0.2.1'))
        self.assertEqual(err.code, 'sg.device.fingerprint_mismatch')
        self.assertFalse(self.device_for(act))

    def test_bad_registration_input(self):
        dev, act, _r = self.agent('s-3', register=False)
        for over in ({'device_name': ''}, {'device_name': 5}, {'app_version': '1.0'}):
            err = self.sg_error(lambda o=over: self.dsvc.register(
                self.company, act, dev.activation_body(**o), '192.0.2.1'))
            self.assertEqual(err.code, 'sg.request.invalid', over)

    def test_device_supplied_text_is_cleaned(self):
        _dev, act, _r = self.agent('s-4', device_name='  PC\x07-Sales ')
        self.assertEqual(self.device_for(act).name, 'PC-Sales')

    # ------------------------------------------------------------------ the approval gate
    def test_pending_device_can_ask_its_state_but_send_nothing(self):
        _dev, act, _r = self.agent('s-5')
        me = self.dsvc.me(self.company, act, {}, '203.0.113.9')
        self.assertEqual((me['state'], me['policy_version']), ('pending', 0))
        rec = self.device_for(act)
        for name, call in (
                ('heartbeat', lambda: self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9')),
                ('health', lambda: self.dsvc.health(self.company, act, self.health_body(), '203.0.113.9')),
                ('policy', lambda: self.dsvc.policy(self.company, act, {}, '203.0.113.9')),
                ('ack', lambda: self.dsvc.policy_ack(self.company, act, {'version': 1}, '203.0.113.9'))):
            err = self.sg_error(call)
            self.assertEqual((err.code, err.status), ('sg.device.not_approved', 403), name)
            self.assertEqual(err.details, {'state': 'pending'})
        self.assertFalse(self.env['secure.guard.device.health'].sudo().search(
            [('device_id', '=', rec.id)]))
        self.assertEqual(rec.policy_version, 0)

    def test_refusals_are_logged_once_per_hour(self):
        _dev, act, _r = self.agent('s-6')
        for _i in range(3):
            self.sg_error(lambda: self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9'))
        rec = self.device_for(act)
        self.assertEqual(self.log_events(rec).count('upload_refused'), 1)

    def test_unregistered_installation_cannot_send_data(self):
        _dev, act, _r = self.agent('s-7', register=False)
        err = self.sg_error(lambda: self.dsvc.heartbeat(self.company, act, {}, '192.0.2.1'))
        self.assertEqual(err.code, 'sg.device.not_registered')
        self.assertEqual(self.dsvc.me(self.company, act, {}, '192.0.2.1')['state'], 'unregistered')

    def test_suspended_device_is_cut_off_and_resumes(self):
        _dev, act, rec = self.approved_agent('s-8')
        self.assertEqual(self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9')['state'], 'approved')
        rec.with_user(self.owner)._transition('suspend', 'check')
        err = self.sg_error(lambda: self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9'))
        self.assertEqual((err.code, err.details), ('sg.device.not_approved', {'state': 'suspended'}))
        self.assertEqual(self.dsvc.me(self.company, act, {}, '203.0.113.9')['state'], 'suspended')
        rec.with_user(self.owner).action_resume()
        self.assertEqual(self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9')['state'], 'approved')

    def test_revoked_installation_can_only_learn_it_was_revoked(self):
        dev, act, rec = self.approved_agent('s-9')
        token = self.token(dev)
        rec.with_user(self.owner)._transition('revoke', 'stolen')
        # normal endpoints: the token no longer maps to an active installation
        self.assertEqual(self.sg_error(lambda: self.svc.authenticate(
            self.company, 'Bearer ' + token)).code, 'sg.device.auth_failed')
        # but it may still ask who it is, and is told
        act2 = self.svc.authenticate(self.company, 'Bearer ' + token, allow_revoked=True)
        me = self.dsvc.me(self.company, act2, {}, '203.0.113.9')
        self.assertEqual(me['state'], 'revoked')
        self.assertNotIn('policy_version', me)
        self.assertIn('reconnected_after_revoke', self.log_events(rec))

    def test_licence_suspension_stops_the_device_too(self):
        _dev, act, rec = self.approved_agent('s-10')
        self.lic.action_suspend(reason='unpaid')
        err = self.sg_error(lambda: self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9'))
        self.assertEqual(err.code, 'sg.license.suspended')

    # ------------------------------------------------------------------ approved flows
    def test_heartbeat_marks_online_and_reports_policy_version(self):
        _dev, act, rec = self.approved_agent('s-11')
        res = self.dsvc.heartbeat(self.company, act, {'app_version': '1.0.1'}, '203.0.113.50')
        self.assertEqual((rec.presence, rec.public_ip, rec.agent_version),
                         ('online', '203.0.113.50', '1.0.1'))
        self.assertEqual(res['policy_version'], 1)
        err = self.sg_error(lambda: self.dsvc.heartbeat(
            self.company, act, {'app_version': 'x'}, '203.0.113.50'))
        self.assertEqual(err.code, 'sg.request.invalid')

    def test_policy_is_signed_bound_and_health_only(self):
        dev, act, rec = self.approved_agent('s-12')
        res = self.dsvc.policy(self.company, act, {}, '203.0.113.9')
        signed = res['policy']
        pub = self.company.sg_signing_public_key
        self.assertTrue(crypto.verify_bytes(
            pub, crypto.canonical_json(signed['body']).encode(), signed['signature']))
        self.assertEqual(signed['key_id'], self.company.sg_signing_key_id)
        body = signed['body']
        self.assertEqual((body['tenant'], body['device_id'], body['version']),
                         ('acme-test', dev.install_id, 1))
        enabled = [k for k, v in body['categories'].items() if v['enabled']]
        self.assertEqual(enabled, ['health'])

    def test_policy_unchanged_then_version_bumps_when_settings_change(self):
        _dev, act, rec = self.approved_agent('s-13')
        first = self.dsvc.policy(self.company, act, {}, '203.0.113.9')['policy']
        same = self.dsvc.policy(self.company, act, {
            'have_version': 1, 'have_not_after': first['body']['not_after']}, '203.0.113.9')
        self.assertEqual(same, {'unchanged': True, 'version': 1})
        self.company.sg_agent_heartbeat_seconds = 120
        self.company.sg_agent_offline_after_seconds = 600
        newer = self.dsvc.policy(self.company, act, {
            'have_version': 1, 'have_not_after': first['body']['not_after']}, '203.0.113.9')
        self.assertEqual(newer['policy']['body']['version'], 2)
        self.assertEqual(newer['policy']['body']['heartbeat_seconds'], 120)
        self.assertIn('policy_changed', self.log_events(rec))

    def test_policy_bad_arguments(self):
        _dev, act, _rec = self.approved_agent('s-14')
        for body in ({'have_version': 'x'}, {'have_not_after': 'tomorrow'}):
            self.assertEqual(self.sg_error(lambda b=body: self.dsvc.policy(
                self.company, act, b, '203.0.113.9')).code, 'sg.request.invalid')

    def test_policy_ack(self):
        _dev, act, rec = self.approved_agent('s-15')
        self.dsvc.policy(self.company, act, {}, '203.0.113.9')
        self.dsvc.policy_ack(self.company, act, {'version': 1}, '203.0.113.9')
        self.assertEqual(rec.policy_applied_version, 1)
        for v in (0, 2, True, '1'):
            self.assertEqual(self.sg_error(lambda x=v: self.dsvc.policy_ack(
                self.company, act, {'version': x}, '203.0.113.9')).code, 'sg.request.invalid')

    def test_health_sample_stored_and_duplicate_ignored(self):
        _dev, act, rec = self.approved_agent('s-16')
        body = self.health_body()
        self.assertEqual(self.dsvc.health(self.company, act, body, '203.0.113.9'),
                         {'accepted': True, 'duplicate': False})
        self.assertEqual(self.dsvc.health(self.company, act, body, '203.0.113.9'),
                         {'accepted': True, 'duplicate': True})
        self.assertEqual(len(rec.health_ids), 1)
        self.assertEqual((rec.last_disk_free_percent, rec.last_uptime_seconds), (44.5, 7200))

    def test_health_rejects_anything_beyond_the_agreed_fields(self):
        _dev, act, rec = self.approved_agent('s-17')
        for extra in ({'username': 'amina'}, {'foreground_app': 'excel.exe'},
                      {'screenshot': 'AAAA'}, {'browsing': ['example.com']}):
            err = self.sg_error(lambda e=extra: self.dsvc.health(
                self.company, act, self.health_body(**e), '203.0.113.9'))
            self.assertEqual(err.code, 'sg.request.invalid', extra)
        self.assertFalse(rec.health_ids)

    def test_health_retention_cron(self):
        from datetime import timedelta
        from odoo import fields
        _dev, act, rec = self.approved_agent('s-18')
        old = fields.Datetime.now() - timedelta(days=40)
        self.env['secure.guard.device.health'].sudo().create({
            'device_id': rec.id, 'collected_at': old, 'received_at': old})
        self.dsvc.health(self.company, act, self.health_body(), '203.0.113.9')
        self.env['secure.guard.device.health']._cron_purge()
        self.assertEqual(len(rec.health_ids), 1)

    def test_rate_limit(self):
        _dev, act, _rec = self.approved_agent('s-19')
        # Enrolment and approval already spent part of the budget, so count calls until the refusal.
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_device.rl.api', '5/300')
        last = None
        for _i in range(8):
            try:
                self.dsvc.heartbeat(self.company, act, {}, '203.0.113.9')
            except SGError as exc:
                last = exc
                break
        self.assertIsNotNone(last, 'the budget was never enforced')
        self.assertEqual((last.code, last.status), ('sg.rate_limited', 429))
