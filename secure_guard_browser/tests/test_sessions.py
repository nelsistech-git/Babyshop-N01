# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests.common import tagged

from .common import GOOD_PASSWORD, BrowserCommon, FakeDevice

IP = '192.0.2.10'


@tagged('post_install', '-at_install')
class TestSessions(BrowserCommon):

    def status(self, token, heartbeat=False):
        return self.bsvc.session_status(self.company, token, IP, heartbeat=heartbeat)

    def config(self, token):
        return self.bsvc.client_config(self.company, token, IP)

    def refresh(self, token, act=None):
        return self.bsvc.refresh(self.company, act or self.act, {'refresh_token': token}, IP)

    def session_of(self, user):
        return self.env['secure.guard.browser.session'].sudo().search(
            [('user_id', '=', user.id)], order='id desc', limit=1)

    # ------------------------------------------------------------ protected services
    def test_valid_session_reaches_protected_services(self):
        user, sess = self.signed_in()
        st = self.status(sess['access_token'])
        self.assertEqual((st['state'], st['user']['login']), ('active', 'rahim'))
        self.assertEqual(self.config(sess['access_token'])['erp_url'], 'https://erp.example.test/web')
        self.assertEqual(sess['idle_timeout_seconds'], 1800)

    def test_garbage_and_foreign_tokens_are_rejected(self):
        user, sess = self.signed_in()
        for bad in ('', 'nope', 'sgu1a_' + 'A' * 43, sess['refresh_token'], 'Bearer x'):
            err = self.sg_error(self.status, bad)
            self.assertEqual((err.code, err.status), ('sg.auth.session_invalid', 401), bad)
        other = self.env['res.company'].browse(self.company2.id)
        err = self.sg_error(self.bsvc.session_status, other, sess['access_token'], IP)   # wrong tenant
        self.assertEqual(err.code, 'sg.auth.session_invalid')

    # ------------------------------------------------------------ revocation
    def test_revoked_session_cannot_continue(self):
        user, sess = self.signed_in()
        row = self.session_of(user)
        row.with_user(self.bmanager).action_revoke()
        self.assertEqual(row.state, 'revoked')
        for call in (lambda: self.status(sess['access_token']),
                     lambda: self.status(sess['access_token'], heartbeat=True),
                     lambda: self.config(sess['access_token']),
                     lambda: self.refresh(sess['refresh_token'])):
            err = self.sg_error(call)
            self.assertEqual((err.code, err.status), ('sg.auth.session_invalid', 401))
        self.assertEqual(self.sg_error(lambda: self.status(sess['access_token'])).details['reason'],
                         'revoked')
        self.assertIn('session_revoked', self.events(user))

    def test_revoke_all_sessions_of_a_user(self):
        user, sess = self.signed_in()
        user.with_user(self.bmanager).action_revoke_sessions(reason='Lost laptop')
        self.assertEqual(self.sg_error(lambda: self.config(sess['access_token'])).code,
                         'sg.auth.session_invalid')

    def test_suspension_cuts_live_session_immediately(self):
        user, sess = self.signed_in()
        user.action_suspend(reason='Investigation')
        self.assertEqual(self.sg_error(lambda: self.config(sess['access_token'])).code,
                         'sg.auth.session_invalid')

    def test_suspension_is_enforced_even_if_nobody_closed_the_session(self):
        """Defence in depth: flip the state behind the service's back, as a failed job would."""
        user, sess = self.signed_in()
        user.sudo().write({'state': 'suspended'})
        err = self.sg_error(lambda: self.status(sess['access_token']))
        self.assertEqual((err.code, err.details['reason']), ('sg.auth.session_invalid', 'blocked'))
        self.assertEqual(self.session_of(user).state, 'revoked')

    def test_device_grant_removed_or_installation_revoked_ends_session(self):
        user, sess = self.signed_in()
        self.act.sudo().with_context(tracking_disable=True)._end('revoked', 'test', actor_type='user')
        err = self.sg_error(lambda: self.status(sess['access_token']))
        self.assertEqual(err.details['reason'], 'device_revoked')

    def test_licence_suspension_ends_session(self):
        user, sess = self.signed_in()
        self.lic.action_suspend(reason='Unpaid')
        err = self.sg_error(lambda: self.status(sess['access_token']))
        self.assertEqual(err.details['reason'], 'license')

    # ------------------------------------------------------------ expiry
    def test_idle_expiry(self):
        user, sess = self.signed_in()
        row = self.session_of(user)
        row.sudo().write({'last_seen_at': fields.Datetime.now() - timedelta(minutes=31)})
        err = self.sg_error(lambda: self.status(sess['access_token']))
        self.assertEqual((err.code, err.details['reason']), ('sg.auth.session_invalid', 'idle'))
        self.assertEqual(row.state, 'expired')
        self.assertEqual(self.sg_error(lambda: self.refresh(sess['refresh_token'])).code,
                         'sg.auth.session_invalid')

    def test_heartbeat_keeps_session_alive(self):
        user, sess = self.signed_in()
        row = self.session_of(user)
        row.sudo().write({'last_seen_at': fields.Datetime.now() - timedelta(minutes=29)})
        self.status(sess['access_token'], heartbeat=True)
        self.assertTrue((fields.Datetime.now() - row.last_seen_at).total_seconds() < 60)

    def test_absolute_expiry(self):
        user, sess = self.signed_in()
        row = self.session_of(user)
        row.sudo().write({'expires_at': fields.Datetime.now() - timedelta(seconds=1)})
        err = self.sg_error(lambda: self.status(sess['access_token']))
        self.assertEqual(err.details['reason'], 'expired')

    def test_cron_closes_stale_sessions(self):
        user, sess = self.signed_in()
        row = self.session_of(user)
        row.sudo().write({'last_seen_at': fields.Datetime.now() - timedelta(hours=2)})
        self.env['secure.guard.browser.session']._cron_expire_sessions()
        row.invalidate_recordset()
        self.assertEqual(row.state, 'expired')
        self.assertIn('session_expired', self.events(user))

    def test_access_token_expiry_is_refreshable(self):
        user, sess = self.signed_in()
        row = self.session_of(user)
        row.sudo().write({'access_expires_at': fields.Datetime.now() - timedelta(seconds=1)})
        err = self.sg_error(lambda: self.status(sess['access_token']))
        self.assertEqual((err.code, err.status), ('sg.auth.token_expired', 401))
        new = self.refresh(sess['refresh_token'])['session']
        self.assertEqual(self.status(new['access_token'])['state'], 'active')

    # ------------------------------------------------------------ refresh rotation
    def test_refresh_rotates_and_old_access_token_dies(self):
        user, sess = self.signed_in()
        new = self.refresh(sess['refresh_token'])['session']
        self.assertNotEqual(new['refresh_token'], sess['refresh_token'])
        self.assertEqual(self.sg_error(lambda: self.status(sess['access_token'])).code,
                         'sg.auth.session_invalid')
        self.assertEqual(self.status(new['access_token'])['state'], 'active')

    def test_refresh_token_reuse_revokes_session_and_alerts(self):
        user, sess = self.signed_in()
        new = self.refresh(sess['refresh_token'])['session']
        err = self.sg_error(lambda: self.refresh(sess['refresh_token']))       # the stolen, old one
        self.assertEqual((err.code, err.details['reason']), ('sg.auth.session_invalid', 'reuse'))
        self.assertEqual(self.sg_error(lambda: self.status(new['access_token'])).code,
                         'sg.auth.session_invalid')                               # thief and owner both out
        self.assertEqual(self.alerts('refresh_reuse').severity, 'high')
        self.assertIn('refresh_reuse', self.events(user))

    def test_refresh_token_only_works_on_its_own_device(self):
        user, sess = self.signed_in()
        dev2 = FakeDevice('thief-pc')
        _d, _r = self.activate(self.make_license(start=True)[1], dev2)
        act2 = self.env['secure.guard.license.activation'].search([('install_id', '=', dev2.install_id)])
        self.assertEqual(self.sg_error(lambda: self.refresh(sess['refresh_token'], act=act2)).code,
                         'sg.auth.session_invalid')
        self.assertEqual(self.status(sess['access_token'])['state'], 'active')   # owner unaffected

    # ------------------------------------------------------------ sign-out and limits
    def test_logout_is_idempotent_and_silent(self):
        user, sess = self.signed_in()
        self.assertEqual(self.bsvc.logout(self.company, sess['access_token'], IP), {})
        self.assertEqual(self.bsvc.logout(self.company, sess['access_token'], IP), {})
        self.assertEqual(self.bsvc.logout(self.company, 'garbage', IP), {})
        self.assertEqual(self.sg_error(lambda: self.status(sess['access_token'])).code,
                         'sg.auth.session_invalid')
        self.assertEqual(self.session_of(user).state, 'closed')
        self.assertIn('logout', self.events(user))

    def test_new_sign_in_supersedes_session_on_same_installation(self):
        user, first = self.signed_in()
        second = self.login('rahim', GOOD_PASSWORD)['session']
        self.assertEqual(self.sg_error(lambda: self.status(first['access_token'])).code,
                         'sg.auth.session_invalid')
        self.assertEqual(self.status(second['access_token'])['state'], 'active')

    def test_concurrent_session_limit(self):
        self.policy.max_concurrent_sessions = 1
        user, first = self.signed_in()
        dev2 = FakeDevice('second-pc')
        _d, _r = self.activate(self.make_license(start=True)[1], dev2)
        act2 = self.env['secure.guard.license.activation'].search([('install_id', '=', dev2.install_id)])
        self.env['secure.guard.browser.access'].create(
            {'user_id': user.id, 'device_id': act2.device_id.id})
        self.login('rahim', GOOD_PASSWORD, act=act2)
        self.assertEqual(self.sg_error(lambda: self.status(first['access_token'])).code,
                         'sg.auth.session_invalid')

    def test_tokens_are_stored_hashed(self):
        user, sess = self.signed_in()
        for token in (sess['access_token'], sess['refresh_token']):
            for col in ('access_hash', 'refresh_hash', 'prev_refresh_hash'):
                self.env.cr.execute(
                    'SELECT count(*) FROM secure_guard_browser_session WHERE %s = %%s' % col, [token])
                self.assertEqual(self.env.cr.fetchone()[0], 0)

    def test_config_needs_configuration(self):
        user, sess = self.signed_in()
        self.env['secure.guard.browser.config'].sudo().search([('company_id', '=', self.company.id)]).unlink()
        err = self.sg_error(lambda: self.config(sess['access_token']))
        self.assertEqual((err.code, err.status), ('sg.browser.not_configured', 409))
