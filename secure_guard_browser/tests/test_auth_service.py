# -*- coding: utf-8 -*-
from odoo.tests.common import tagged

from .common import GOOD_PASSWORD, BrowserCommon, FakeDevice

IP = '192.0.2.10'


@tagged('post_install', '-at_install')
class TestLogin(BrowserCommon):

    # ------------------------------------------------------------ first login flow
    def test_first_login_forces_password_change(self):
        user, temp = self.new_user()
        r = self.login('rahim', temp)
        self.assertEqual(r['status'], 'password_change_required')
        self.assertEqual(r['reason'], 'temporary')
        self.assertNotIn('session', r)
        self.assertTrue(r['policy']['min_length'] >= 8)
        # Ticket alone does not open a session; a weak password is refused and the ticket survives.
        err = self.sg_error(self.bsvc.password_change, self.company, self.act,
                            {'change_ticket': r['change_ticket'], 'new_password': 'short'}, IP)
        self.assertEqual((err.code, err.status), ('sg.auth.password_policy', 422))
        self.assertTrue(err.details['violations'])
        err = self.sg_error(self.bsvc.password_change, self.company, self.act,
                            {'change_ticket': r['change_ticket'], 'new_password': temp}, IP)
        self.assertEqual(err.code, 'sg.auth.password_policy')       # cannot keep the temporary one
        ok = self.bsvc.password_change(self.company, self.act, {
            'change_ticket': r['change_ticket'], 'new_password': GOOD_PASSWORD}, IP)
        self.assertEqual(ok['status'], 'ok')
        self.assertTrue(ok['session']['access_token'].startswith('sgu1a_'))
        self.assertEqual(ok['user']['login'], 'rahim')
        self.assertFalse(user.must_change_password)
        # The ticket is single use.
        err = self.sg_error(self.bsvc.password_change, self.company, self.act,
                            {'change_ticket': r['change_ticket'], 'new_password': 'Another-Pass-9876'}, IP)
        self.assertEqual(err.code, 'sg.auth.ticket_expired')
        # The temporary password no longer works; the new one does, without another change.
        self.assertEqual(self.sg_error(self.login, 'rahim', temp).code, 'sg.auth.invalid_credentials')
        self.assertEqual(self.login('rahim', GOOD_PASSWORD)['status'], 'ok')

    def test_password_may_not_contain_user_id_or_repeat_history(self):
        user, temp = self.new_user('rahim.uddin')
        r = self.login('rahim.uddin', temp)
        err = self.sg_error(self.bsvc.password_change, self.company, self.act, {
            'change_ticket': r['change_ticket'], 'new_password': 'Rahim.Uddin-2026!'}, IP)
        self.assertEqual(err.code, 'sg.auth.password_policy')
        self.bsvc.password_change(self.company, self.act, {
            'change_ticket': r['change_ticket'], 'new_password': GOOD_PASSWORD}, IP)
        user.action_reset_password()
        wiz = self.env['secure.guard.browser.credential.wizard'].search([], order='id desc', limit=1)
        r2 = self.login('rahim.uddin', wiz.secret_text)
        err = self.sg_error(self.bsvc.password_change, self.company, self.act, {
            'change_ticket': r2['change_ticket'], 'new_password': GOOD_PASSWORD}, IP)
        self.assertIn('reuse', ' '.join(err.details['violations']))

    def test_expired_temp_password_blocks_login(self):
        user, temp = self.new_user()
        user.sudo().write({'temp_password_expires': '2000-01-01 00:00:00'})
        self.assertEqual(self.sg_error(self.login, 'rahim', temp).code, 'sg.auth.password_expired')
        self.assertIn('login_temp_expired', self.events(user))

    def test_password_age_forces_change(self):
        user, _s = self.signed_in()
        user.sudo().write({'password_changed_at': '2000-01-01 00:00:00'})
        r = self.login('rahim', GOOD_PASSWORD)
        self.assertEqual((r['status'], r['reason']), ('password_change_required', 'expired'))

    # ------------------------------------------------------------ credentials and lockout
    def test_unknown_user_and_wrong_password_look_identical(self):
        self.new_user()
        a = self.sg_error(self.login, 'rahim', 'Wrong-Password-1')
        b = self.sg_error(self.login, 'nobody', 'Wrong-Password-1')
        self.assertEqual((a.code, a.status, a.message), (b.code, b.status, b.message))
        for bad in (None, '', 'x' * 500, ['list']):
            c = self.sg_error(self.bsvc.login, self.company, self.act,
                              {'user_id': bad, 'password': 'p'}, IP)
            self.assertEqual(c.code, 'sg.auth.invalid_credentials')
        self.assertEqual(self.sg_error(self.bsvc.login, self.company, self.act,
                                       {'user_id': 'rahim', 'password': ['x']}, IP).code,
                         'sg.auth.invalid_credentials')

    def test_lockout_after_limit_even_with_correct_password(self):
        user, temp = self.new_user()
        self.assertEqual(self.sg_error(self.login, 'rahim', 'Wrong-1-Password').code,
                         'sg.auth.invalid_credentials')
        self.assertEqual(self.sg_error(self.login, 'rahim', 'Wrong-2-Password').code,
                         'sg.auth.invalid_credentials')
        err = self.sg_error(self.login, 'rahim', 'Wrong-3-Password')       # third failure locks
        self.assertEqual((err.code, err.status), ('sg.auth.locked', 423))
        self.assertTrue(err.retry_after and err.retry_after <= 600)
        err = self.sg_error(self.login, 'rahim', temp)                      # right password, still locked
        self.assertEqual(err.code, 'sg.auth.locked')
        self.assertTrue(user.is_locked)
        events = self.events(user)
        self.assertIn('account_locked', events)
        self.assertIn('login_locked', events)
        self.assertTrue(self.alerts('lockout'))
        user.action_unlock()
        self.assertEqual(self.login('rahim', temp)['status'], 'password_change_required')

    def test_failed_login_alert_and_counter_reset_on_success(self):
        user, temp = self.new_user()
        self.sg_error(self.login, 'rahim', 'Wrong-1-Password')
        self.sg_error(self.login, 'rahim', 'Wrong-2-Password')
        alert = self.alerts('failed_logins')
        self.assertEqual(len(alert), 1)
        self.assertEqual(alert.user_id, user)
        self.assertEqual(alert.state, 'new')
        self.assertEqual(user.failed_attempts, 2)
        self.login('rahim', temp)
        self.assertEqual(user.failed_attempts, 0)

    def test_unknown_ids_get_locked_like_real_ones(self):
        codes = [self.sg_error(self.login, 'ghost.user', 'Wrong-Password-%d' % i).code
                 for i in range(4)]
        self.assertEqual(codes[:2], ['sg.auth.invalid_credentials'] * 2)
        self.assertEqual(codes[-1], 'sg.auth.locked')
        self.assertTrue(self.env['secure.guard.browser.login.log'].sudo().search_count(
            [('event', '=', 'login_unknown')]))

    def test_password_spraying_from_one_address_raises_alert(self):
        self.policy.alert_ip_threshold = 3
        for i in range(3):
            self.sg_error(self.login, 'spray%d' % i, 'Wrong-Password-1', ip='198.51.100.77')
        self.assertTrue(self.alerts('ip_spray').filtered(lambda a: a.ip == '198.51.100.77'))

    def test_typed_password_in_user_id_field_is_not_logged(self):
        self.sg_error(self.login, 'Pa$$ w0rd with spaces!', 'x')
        logged = self.env['secure.guard.browser.login.log'].sudo().search([('event', '=', 'login_unknown')])
        self.assertEqual(logged[0].login_attempted, '(invalid format)')

    # ------------------------------------------------------------ suspended / disabled
    def test_suspended_user_cannot_log_in(self):
        user, session = self.signed_in()
        user.action_suspend(reason='Policy breach')
        err = self.sg_error(self.login, 'rahim', GOOD_PASSWORD)
        self.assertEqual((err.code, err.status), ('sg.auth.disabled', 403))
        self.assertEqual(err.details['reason'], 'suspended')
        self.assertIn('login_suspended', self.events(user))
        self.assertTrue(self.alerts('suspended_attempt'))
        # A wrong password on a suspended account is indistinguishable from any other wrong password.
        self.assertEqual(self.sg_error(self.login, 'rahim', 'Wrong-Password-1').code,
                         'sg.auth.invalid_credentials')
        user.action_resume()
        self.assertEqual(self.login('rahim', GOOD_PASSWORD)['status'], 'ok')

    def test_disabled_user_cannot_log_in(self):
        user, _s = self.signed_in()
        user.action_disable(reason='Left')
        self.assertEqual(self.sg_error(self.login, 'rahim', GOOD_PASSWORD).details['reason'], 'disabled')

    def test_archived_user_cannot_log_in(self):
        user, _s = self.signed_in()
        user.active = False
        self.assertEqual(self.sg_error(self.login, 'rahim', GOOD_PASSWORD).code, 'sg.auth.disabled')

    def test_draft_user_cannot_log_in(self):
        self.Users.create({'login': 'draftie', 'name': 'D', 'company_id': self.company.id})
        self.assertEqual(self.sg_error(self.login, 'draftie', 'Anything-Goes-1').code,
                         'sg.auth.invalid_credentials')

    # ------------------------------------------------------------ device and licence gates
    def test_unassigned_device_is_refused_after_password_check(self):
        user, temp = self.new_user(grant=False)
        err = self.sg_error(self.login, 'rahim', temp)
        self.assertEqual((err.code, err.status, err.details['state']),
                         ('sg.device.not_authorised', 403, 'pending'))
        self.assertTrue(self.alerts('device_denied'))
        # ...but a wrong password still just says "wrong password" (no device probing).
        self.assertEqual(self.sg_error(self.login, 'rahim', 'Wrong-Password-1').code,
                         'sg.auth.invalid_credentials')
        user.device_policy = 'company'
        self.assertEqual(self.login('rahim', temp)['status'], 'password_change_required')

    def test_grant_is_per_device(self):
        user, temp = self.new_user()
        dev2 = FakeDevice('browser-pc-2')
        lic2, serial2 = self.make_license(start=True)
        _d, _r = self.activate(serial2, dev2)
        act2 = self.env['secure.guard.license.activation'].search([('install_id', '=', dev2.install_id)])
        self.assertEqual(self.sg_error(self.login, 'rahim', temp, act=act2).code,
                         'sg.device.not_authorised')

    def test_agent_installation_cannot_use_browser_api(self):
        user, temp = self.new_user()
        agent = FakeDevice('agent-pc', product='agent')
        _d, _r = self.activate(self.make_license(start=True)[1], agent)
        act = self.env['secure.guard.license.activation'].search([('install_id', '=', agent.install_id)])
        self.assertEqual(self.sg_error(self.login, 'rahim', temp, act=act).code,
                         'sg.device.auth_failed')

    def test_suspended_or_revoked_licence_blocks_sign_in(self):
        user, temp = self.new_user()
        self.lic.action_suspend(reason='Unpaid')
        self.assertEqual(self.sg_error(self.login, 'rahim', temp).code, 'sg.license.suspended')
        self.lic.action_resume()
        self.assertEqual(self.login('rahim', temp)['status'], 'password_change_required')

    # ------------------------------------------------------------ MFA
    def _mfa_user(self):
        user, temp = self.new_user()
        user.action_setup_mfa()
        return user, temp

    def test_mfa_flow(self):
        user, temp = self._mfa_user()
        r = self.login('rahim', temp)
        self.assertEqual(r['status'], 'mfa_required')
        self.assertNotIn('session', r)
        err = self.sg_error(self.bsvc.mfa_verify, self.company, self.act,
                            {'mfa_ticket': r['mfa_ticket'], 'code': '000000'}, IP)
        self.assertEqual(err.code, 'sg.auth.mfa_invalid')
        code = self.totp_now(user)
        r2 = self.bsvc.mfa_verify(self.company, self.act, {'mfa_ticket': r['mfa_ticket'], 'code': code}, IP)
        self.assertEqual(r2['status'], 'password_change_required')     # MFA first, then the change
        self.assertIn('mfa_ok', self.events(user))

    def test_mfa_code_cannot_be_replayed(self):
        user, temp = self._mfa_user()
        r = self.login('rahim', temp)
        code = self.totp_now(user)
        self.bsvc.mfa_verify(self.company, self.act, {'mfa_ticket': r['mfa_ticket'], 'code': code}, IP)
        r = self.login('rahim', temp)                                   # fresh ticket, same code
        err = self.sg_error(self.bsvc.mfa_verify, self.company, self.act,
                            {'mfa_ticket': r['mfa_ticket'], 'code': code}, IP)
        self.assertEqual(err.code, 'sg.auth.mfa_invalid')

    def test_mfa_ticket_is_single_use_device_bound_and_attempt_limited(self):
        user, temp = self._mfa_user()
        r = self.login('rahim', temp)
        # Another installation cannot use this ticket.
        dev2 = FakeDevice('other-pc')
        _d, _r = self.activate(self.make_license(start=True)[1], dev2)
        act2 = self.env['secure.guard.license.activation'].search([('install_id', '=', dev2.install_id)])
        err = self.sg_error(self.bsvc.mfa_verify, self.company, act2,
                            {'mfa_ticket': r['mfa_ticket'], 'code': '123456'}, IP)
        self.assertEqual(err.code, 'sg.auth.mfa_expired')
        # Unknown tickets look the same.
        err = self.sg_error(self.bsvc.mfa_verify, self.company, self.act,
                            {'mfa_ticket': 'sgu1t_' + 'A' * 43, 'code': '123456'}, IP)
        self.assertEqual(err.code, 'sg.auth.mfa_expired')

    def test_wrong_codes_lock_the_account(self):
        user, temp = self._mfa_user()
        r = self.login('rahim', temp)
        codes = []
        for _i in range(3):
            codes.append(self.sg_error(self.bsvc.mfa_verify, self.company, self.act,
                                       {'mfa_ticket': r['mfa_ticket'], 'code': '000000'}, IP).code)
        self.assertEqual(codes, ['sg.auth.mfa_invalid', 'sg.auth.mfa_invalid', 'sg.auth.locked'])
        self.assertTrue(user.is_locked)
        # A correct password alone does not reset the counter, so MFA cannot be farmed.
        self.assertEqual(self.sg_error(self.login, 'rahim', temp).code, 'sg.auth.locked')

    def test_suspension_between_password_and_code_is_honoured(self):
        user, temp = self._mfa_user()
        r = self.login('rahim', temp)
        user.action_suspend(reason='x')
        err = self.sg_error(self.bsvc.mfa_verify, self.company, self.act,
                            {'mfa_ticket': r['mfa_ticket'], 'code': self.totp_now(user)}, IP)
        self.assertEqual(err.code, 'sg.auth.disabled')

    # ------------------------------------------------------------ forgot password
    def test_forgot_is_uniform_and_only_alerts_for_real_accounts(self):
        user, _t = self.new_user()
        for who in ('rahim', 'nobody', '', 5):
            out, status = self.bsvc.password_forgot(self.company, self.act, {'user_id': who}, IP)
            self.assertEqual((out, status), ({'cooldown_seconds': 60}, 202))
        alerts = self.alerts('reset_request')
        self.assertEqual(alerts.user_id, user)
        self.assertEqual(alerts.severity, 'low')
        self.assertIn('password_forgot', self.events(user))

    # ------------------------------------------------------------ hygiene
    def test_no_plaintext_secrets_anywhere(self):
        user, temp = self.new_user()
        self.sg_error(self.login, 'rahim', 'Wrong-Password-Marker-77')
        self.login('rahim', temp)
        for table, col in (('secure_guard_browser_user', 'password_hash'),
                           ('secure_guard_browser_login_log', 'reason'),
                           ('secure_guard_browser_login_log', 'login_attempted'),
                           ('secure_guard_browser_alert', 'message')):
            self.env.cr.execute('SELECT count(*) FROM %s WHERE %s ILIKE %%s' % (table, col),
                                ['%Marker-77%'])
            self.assertEqual(self.env.cr.fetchone()[0], 0, '%s.%s' % (table, col))
            self.env.cr.execute('SELECT count(*) FROM %s WHERE %s = %%s' % (table, col), [temp])
            self.assertEqual(self.env.cr.fetchone()[0], 0, '%s.%s' % (table, col))
