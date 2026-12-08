# -*- coding: utf-8 -*-
import time

from odoo.tests.common import new_test_user

from odoo.addons.secure_guard_license.tests.common import (  # noqa: F401
    ENV_KEYS, MANAGER_GROUPS, VIEWER_GROUPS, FakeDevice, SGCommon)

from ..models import auth_primitives as ap

BROWSER_MANAGER = MANAGER_GROUPS + ',secure_guard_browser.group_browser_manager'
BROWSER_VIEWER = VIEWER_GROUPS + ',secure_guard_browser.group_browser_viewer'
GOOD_PASSWORD = 'Blue-Harbour-2026x'


class BrowserCommon(SGCommon):
    """A licensed company with one activated Browser installation and a policy that makes
    lockout and alerts easy to trigger (3 failures lock, 2 raise an alert)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['secure.guard.browser.policy'].sudo().search(
            [('company_id', 'in', (cls.company.id, cls.company2.id))]).unlink()
        cls.policy = cls.env['secure.guard.browser.policy'].create({
            'company_id': cls.company.id, 'max_failed_attempts': 3, 'alert_after_failures': 2,
            'lockout_minutes': 10, 'idle_timeout_minutes': 30, 'session_max_hours': 12,
            'max_concurrent_sessions': 2, 'alert_ip_threshold': 50})
        cls.env['secure.guard.browser.config'].create({
            'company_id': cls.company.id, 'erp_url': 'https://erp.example.test/web'})
        cls.bsvc = cls.env['secure.guard.browser.auth.service']
        cls.Users = cls.env['secure.guard.browser.user']
        cls.bmanager = new_test_user(cls.env, login='sgb_mgr', groups=BROWSER_MANAGER + ',hr.group_hr_user',
                                     company_id=cls.company.id,
                                     company_ids=[(6, 0, cls.company.ids)])
        cls.bviewer = new_test_user(cls.env, login='sgb_view', groups=BROWSER_VIEWER,
                                    company_id=cls.company.id,
                                    company_ids=[(6, 0, cls.company.ids)])
        cls.bmanager2 = new_test_user(cls.env, login='sgb_mgr2', groups=BROWSER_MANAGER,
                                      company_id=cls.company2.id,
                                      company_ids=[(6, 0, cls.company2.ids)])
        cls.lic, serial = cls.make_license_cls()
        cls.dev = FakeDevice('browser-pc-1')
        _dev, _res = cls.activate_cls(serial, cls.dev)
        cls.act = cls.env['secure.guard.license.activation'].search(
            [('install_id', '=', cls.dev.install_id)])
        cls.lic_device = cls.act.device_id

    # --- class-level helpers (the base class ones are instance methods)
    @classmethod
    def make_license_cls(cls):
        lic, serial = cls.License.generate([{'company_id': cls.company.id,
                                             'plan_id': cls.plan_annual.id}])[0]
        lic.action_activate()
        return lic, serial

    @classmethod
    def activate_cls(cls, serial, device):
        res = cls.svc.activate(cls.company, serial, device.activation_body(), '192.0.2.1')
        device.install_id = res['device_id']
        return device, res

    # --- instance helpers
    def new_user(self, login='rahim', activate=True, grant=True, **vals):
        user = self.Users.create(dict({'login': login, 'name': login.title(),
                                       'company_id': self.company.id}, **vals))
        password = None
        if activate:
            action = user.action_activate()
            wiz = self.env[action['res_model']].browse(action['res_id'])
            password = wiz.secret_text
            wiz.action_close()
        if grant:
            self.env['secure.guard.browser.access'].create(
                {'user_id': user.id, 'device_id': self.lic_device.id})
        return user, password

    def login(self, login, password, act=None, ip='192.0.2.10'):
        return self.bsvc.login(self.company, act or self.act,
                               {'user_id': login, 'password': password}, ip)

    def signed_in(self, login='rahim', password=None):
        """-> (user, session payload) for a user that completed the whole first-login flow."""
        user, temp = self.new_user(login)
        r = self.login(login, temp)
        assert r['status'] == 'password_change_required', r
        r = self.bsvc.password_change(self.company, self.act, {
            'change_ticket': r['change_ticket'], 'new_password': password or GOOD_PASSWORD},
            '192.0.2.10')
        assert r['status'] == 'ok', r
        return user, r['session']

    def totp_now(self, user, offset=0):
        return ap.totp_code(user._mfa_secret(), int(time.time() // 30) + offset)

    def alerts(self, kind=None):
        domain = [('company_id', '=', self.company.id)] + ([('kind', '=', kind)] if kind else [])
        return self.env['secure.guard.browser.alert'].sudo().search(domain)

    def events(self, user=None):
        domain = [('user_id', '=', user.id)] if user else [('company_id', '=', self.company.id)]
        return self.env['secure.guard.browser.login.log'].sudo().search(
            domain, order='id').mapped('event')
