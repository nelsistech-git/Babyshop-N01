# -*- coding: utf-8 -*-
"""Phase 11 regression tests: Odoo's generic RPC must not reach privileged code, and managers of one
company must not reach another company's records. (Needs a running Odoo 17 test database.)"""
from odoo.exceptions import AccessError
from odoo.tests.common import new_test_user, tagged

from .common import BrowserCommon


@tagged('post_install', '-at_install', 'sg_phase11')
class TestRpcExposure(BrowserCommon):

    def test_secret_bearing_methods_are_private(self):
        """Public methods can be called by ANY logged-in user over call_kw. These must not exist publicly."""
        expect = {
            'secure.guard.browser.user': ('mfa_secret', 'mfa_check', 'revoke_sessions', 'set_password',
                                          'password_reused', 'device_allowed'),
            'secure.guard.license.throttle': ('peek', 'hit'),
            'secure.guard.browser.ticket': ('bump_attempts', 'consume'),
        }
        for model, names in expect.items():
            rec = self.env[model]
            for name in names:
                self.assertFalse(hasattr(rec, name), '%s.%s is public' % (model, name))
                self.assertTrue(hasattr(rec, '_' + name), '%s._%s is missing' % (model, name))

    def test_service_layer_refuses_ordinary_users(self):
        """The REST services only run in the superuser environment the controllers use."""
        employee = new_test_user(self.env, login='sg_plain', groups='base.group_user',
                                 company_id=self.company.id)
        for model, method, args in (
                ('secure.guard.license.service', 'resolve_company', ('any-slug',)),
                ('secure.guard.license.service', 'meta', (self.company,)),
                ('secure.guard.browser.auth.service', 'login', (self.company, self.act, {}, '192.0.2.1')),
        ):
            svc = self.env(user=employee)[model]
            with self.assertRaises(AccessError, msg='%s.%s' % (model, method)):
                getattr(svc, method)(*args)
        # ...and still work for the controllers (superuser environment)
        self.assertTrue(self.env['secure.guard.license.service'].resolve_company(self.company.sg_tenant_slug))

    def test_other_company_manager_cannot_act_on_browser_user(self):
        victim, _pw = self.new_user('victim')
        env2 = self.env(user=self.bmanager2)
        target = env2['secure.guard.browser.user'].browse(victim.id)
        for action in ('action_unlock', 'action_revoke_sessions', 'action_suspend', 'action_disable_mfa',
                       'action_reset_password'):
            with self.assertRaises(AccessError, msg=action):
                getattr(target, action)()

    def test_generate_cannot_target_another_company(self):
        env2 = self.env(user=self.bmanager2)
        with self.assertRaises(AccessError):
            env2['secure.guard.license'].generate([{'company_id': self.company.id,
                                                    'plan_id': self.plan_annual.id}])
        # their own company is fine
        made = env2['secure.guard.license'].generate([{'company_id': self.company2.id}])
        self.assertEqual(made[0][0].company_id, self.company2)
