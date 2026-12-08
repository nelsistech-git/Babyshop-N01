# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from .common import GOOD_PASSWORD, BrowserCommon


@tagged('post_install', '-at_install')
class TestUserManagement(BrowserCommon):

    def test_login_is_normalised_and_validated(self):
        user = self.Users.create({'login': '  Rahim.Uddin ', 'name': 'R', 'company_id': self.company.id})
        self.assertEqual(user.login, 'rahim.uddin')
        for bad in ('ab', 'has space', "x;y", '-abc'):
            with self.assertRaises(ValidationError):
                self.Users.create({'login': bad, 'name': 'X', 'company_id': self.company.id})

    def test_login_unique_per_company_not_globally(self):
        self.Users.create({'login': 'shared', 'name': 'A', 'company_id': self.company.id})
        self.Users.create({'login': 'shared', 'name': 'B', 'company_id': self.company2.id})
        with self.assertRaises(Exception):
            with self.cr.savepoint():
                self.Users.create({'login': 'SHARED', 'name': 'C', 'company_id': self.company.id})

    def test_employee_link_and_one_account_per_employee(self):
        emp = self.env['hr.employee'].create({'name': 'Karim Hossain', 'company_id': self.company.id})
        user = self.Users.create({'login': 'karim', 'company_id': self.company.id, 'employee_id': emp.id})
        self.assertEqual(user.name, 'Karim Hossain')
        with self.assertRaises(ValidationError):
            self.Users.create({'login': 'karim2', 'name': 'K2', 'company_id': self.company.id,
                               'employee_id': emp.id})
        other = self.env['hr.employee'].create({'name': 'Other', 'company_id': self.company2.id})
        with self.assertRaises(ValidationError):
            self.Users.create({'login': 'wrongco', 'name': 'W', 'company_id': self.company.id,
                               'employee_id': other.id})

    def test_activation_issues_one_time_password_stored_only_as_hash(self):
        user = self.Users.create({'login': 'newbie', 'name': 'N', 'company_id': self.company.id})
        self.assertEqual(user.state, 'draft')
        action = user.action_activate()
        wiz = self.env[action['res_model']].browse(action['res_id'])
        temp = wiz.secret_text
        self.assertTrue(temp)
        self.assertEqual((user.state, user.must_change_password), ('active', True))
        self.assertTrue(user.temp_password_expires)
        stored = user.sudo().password_hash
        self.assertNotIn(temp, stored)
        self.assertTrue(stored.startswith(('$argon2', '$scrypt$')))
        wiz.action_close()
        self.assertFalse(wiz.secret_text)               # erased once the dialog closes
        self.env.cr.execute("SELECT count(*) FROM secure_guard_browser_user WHERE "
                            "password_hash = %s OR password_history = %s", [temp, temp])
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        with self.assertRaises(UserError):
            user.action_activate()                      # already active

    def test_reset_password_ends_sessions_and_old_password_dies(self):
        user, session = self.signed_in()
        self.assertEqual(user.session_count, 1)
        action = user.action_reset_password()
        new_temp = self.env[action['res_model']].browse(action['res_id']).secret_text
        self.assertEqual(user.session_count, 0)
        self.assertTrue(user.must_change_password)
        self.assertEqual(self.sg_error(self.login, 'rahim', GOOD_PASSWORD).code,
                         'sg.auth.invalid_credentials')
        self.assertEqual(self.login('rahim', new_temp)['status'], 'password_change_required')

    def test_suspend_resume_disable(self):
        user, session = self.signed_in()
        user.action_suspend(reason='Investigation')
        self.assertEqual(user.state, 'suspended')
        self.assertEqual(user.session_count, 0)          # live sessions end at once
        with self.assertRaises(UserError):
            user.action_suspend(reason='again')
        user.action_resume()
        self.assertEqual(user.state, 'active')
        user.action_disable(reason='Left the company')
        self.assertEqual(user.state, 'disabled')
        user.action_activate()                           # re-enable keeps the credentials
        self.assertEqual(user.state, 'active')
        self.assertIn('user_suspended', self.events(user))

    def test_managers_only_and_protected_fields(self):
        user, _p = self.new_user('prot')
        with self.assertRaises(AccessError):
            user.with_user(self.bviewer).action_suspend(reason='x')
        with self.assertRaises(AccessError):
            user.with_user(self.bviewer).write({'name': 'Changed'})
        with self.assertRaises(AccessError):
            user.with_user(self.bmanager).write({'state': 'active', 'password_hash': 'x'})
        with self.assertRaises(AccessError):
            user.with_user(self.bmanager).write({'failed_attempts': 0})
        user.with_user(self.bmanager).action_suspend(reason='ok')
        self.assertEqual(user.state, 'suspended')
        self.assertIn(self.bmanager, self.env['secure.guard.browser.login.log'].sudo().search(
            [('user_id', '=', user.id), ('event', '=', 'user_suspended')]).actor_user_id)

    def test_password_hash_is_unreadable_for_managers(self):
        user, _p = self.new_user('hid')
        with self.assertRaises(AccessError):
            user.with_user(self.bmanager).password_hash
        with self.assertRaises(AccessError):
            user.with_user(self.bmanager).mfa_secret_enc

    def test_device_grant_and_removal_end_sessions(self):
        user, session = self.signed_in()
        grant = user.access_ids
        self.assertEqual(len(grant), 1)
        grant.with_user(self.bmanager).unlink()
        self.assertEqual(user.session_count, 0)
        self.assertEqual(self.sg_error(self.login, 'rahim', GOOD_PASSWORD).code,
                         'sg.device.not_authorised')
        self.assertIn('device_removed', self.events(user))

    def test_access_needs_matching_company(self):
        user = self.Users.create({'login': 'cross', 'name': 'C', 'company_id': self.company2.id})
        with self.assertRaises(ValidationError):
            self.env['secure.guard.browser.access'].create(
                {'user_id': user.id, 'device_id': self.lic_device.id})

    def test_tenant_isolation_for_staff(self):
        user, _p = self.new_user('iso')
        self.assertFalse(self.Users.with_user(self.bmanager2).search([('login', '=', 'iso')]))
        with self.assertRaises(AccessError):
            user.with_user(self.bmanager2).read(['name'])
        self.assertFalse(self.env['secure.guard.browser.login.log'].with_user(
            self.bmanager2).search([]))

    def test_mfa_setup_encrypts_secret(self):
        user, _p = self.new_user('mfa1')
        action = user.action_setup_mfa()
        wiz = self.env[action['res_model']].browse(action['res_id'])
        secret = wiz.secret_text
        self.assertTrue(user.mfa_enabled)
        self.assertNotIn(secret, user.sudo().mfa_secret_enc)
        self.assertEqual(user._mfa_secret(), secret)
        self.assertTrue(wiz.extra_text.startswith('otpauth://totp/'))
        with self.assertRaises(UserError):
            user.action_setup_mfa()
        user.action_disable_mfa()
        self.assertFalse(user.mfa_enabled)

    def test_delete_rules(self):
        draft = self.Users.create({'login': 'deleteme', 'name': 'D', 'company_id': self.company.id})
        draft.unlink()
        user, _p = self.new_user('keepme')
        with self.assertRaises(UserError):
            user.unlink()

    def test_login_history_is_immutable(self):
        user, _p = self.new_user('hist')
        log = self.env['secure.guard.browser.login.log'].sudo().search([('user_id', '=', user.id)], limit=1)
        with self.assertRaises(AccessError):
            log.write({'reason': 'x'})
        with self.assertRaises(AccessError):
            log.unlink()
        with self.assertRaises(AccessError):
            self.env['secure.guard.browser.login.log'].with_user(self.bmanager).create(
                {'event': 'login_ok'})

    def test_policy_defaults_and_validation(self):
        pol = self.env['secure.guard.browser.policy'].for_company(self.company2)
        self.assertEqual((pol.min_length, pol.max_failed_attempts), (12, 5))
        with self.assertRaises(ValidationError):
            pol.write({'min_length': 4})
        with self.assertRaises(ValidationError):
            pol.write({'temp_password_length': 12, 'min_length': 20})
