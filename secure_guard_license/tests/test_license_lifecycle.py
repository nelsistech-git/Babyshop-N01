# -*- coding: utf-8 -*-
import os
import re
from datetime import timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from ..models import crypto
from ..models.license import utc_today
from .common import SGCommon

SERIAL_RE = re.compile(r'^([0-9A-HJKMNP-TV-Z]{4}-){7}[0-9A-HJKMNP-TV-Z]{4}$')


@tagged('post_install', '-at_install')
class TestLicenseLifecycle(SGCommon):

    # ---- generation
    def test_generate_unique_serials_and_hash_only_storage(self):
        out = self.License.generate([{'company_id': self.company.id, 'plan_id': self.plan_annual.id}
                                     for _i in range(25)])
        serials = [s for _l, s in out]
        self.assertEqual(len(set(serials)), 25)
        for lic, serial in out:
            self.assertRegex(serial, SERIAL_RE)
            self.assertEqual(lic.state, 'draft')
            self.assertNotIn(serial, lic.name)
            self.assertEqual(lic.serial_prefix, serial[:4])
            self.assertEqual(lic.serial_generation, 1)
            # plaintext is nowhere in the licence row nor in its log
            for table, col in (('secure_guard_license', 'id'), ('secure_guard_license_log', 'license_id')):
                self.env.cr.execute(
                    "SELECT COALESCE(string_agg(row_to_json(t)::text, ' '), '') FROM %s t "
                    "WHERE %s = %%s" % (table, col), [lic.id])
                blob = self.env.cr.fetchone()[0]
                self.assertNotIn(serial, blob)
                self.assertNotIn(serial.replace('-', ''), blob)
            key = crypto.derive_key(ENV_HMAC(), 'license-hmac')
            self.assertEqual(lic.sudo().serial_hash, crypto.hash_serial(key, serial))

    def test_hash_collision_is_blocked_by_database(self):
        lic, _s = self.make_license()
        other, _s2 = self.make_license()
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            other.sudo().write({'serial_hash': lic.sudo().serial_hash})
            other.flush_recordset()

    def test_plan_defaults_and_overrides(self):
        lic, _s = self.make_license(plan=self.plan_trial)
        self.assertEqual((lic.license_type, lic.duration_days, lic.max_devices), ('trial', 14, 3))
        lic2, _s = self.make_license(max_devices=7, label='x')
        self.assertEqual(lic2.max_devices, 7)
        self.assertEqual(lic2.license_type, 'annual')

    def test_cannot_create_without_serial_or_inject_secrets(self):
        with self.assertRaises(UserError):
            self.License.create({'license_type': 'annual'})
        lic, _s = self.License.generate([{'company_id': self.company.id, 'plan_id': self.plan_annual.id,
                                          'serial_hash': 'x' * 64, 'state': 'active'}])[0]
        self.assertEqual(lic.state, 'draft')
        self.assertNotEqual(lic.sudo().serial_hash, 'x' * 64)

    def test_missing_secret_fails_closed(self):
        with patch.dict(os.environ, {'SG_LICENSE_HMAC_KEY': ''}):
            with self.assertRaises(crypto.KeyConfigError):
                self.make_license()

    def test_constraints(self):
        lic, _s = self.make_license()
        with self.assertRaises(ValidationError):
            lic.write({'duration_days': 0})
        with self.assertRaises(ValidationError):
            lic.write({'max_devices': 0})
        with self.assertRaises(ValidationError):
            lic.write({'offline_grace_days': 91})
        with self.assertRaises(ValidationError):
            lic.write({'starts_on': '2026-02-01', 'expires_on': '2026-01-01'})

    # ---- state machine
    def test_activate_sets_term(self):
        lic, _s = self.make_license(plan=self.plan_trial)
        lic.action_activate()
        today = utc_today()
        self.assertEqual((lic.state, lic.starts_on), ('active', today))
        self.assertEqual(lic.expires_on, today + timedelta(days=13))     # 14 days inclusive
        self.assertEqual(lic.days_remaining, 14)
        with self.assertRaises(UserError):
            lic.action_activate()

    def test_suspend_resume_revoke(self):
        lic, _s = self.make_license(start=True)
        with self.assertRaises(UserError):
            lic.action_resume()
        lic.action_suspend(reason='non-payment')
        self.assertEqual((lic.state, lic.suspended_reason), ('suspended', 'non-payment'))
        with self.assertRaises(UserError):
            lic.action_suspend()
        lic.action_resume()
        self.assertEqual(lic.state, 'active')
        lic.action_revoke(reason='fraud')
        self.assertEqual((lic.state, lic.revoked_reason), ('revoked', 'fraud'))
        self.assertTrue(lic.revoked_on)
        lic.action_revoke()                                   # idempotent
        for action in (lic.action_activate, lic.action_suspend, lic.action_resume,
                       lic.action_renew, lic.action_reissue_serial):
            with self.assertRaises(UserError):
                action()

    def test_resume_after_expiry_goes_to_expired(self):
        lic, _s = self.make_license(start=True)
        lic.action_suspend()
        lic.sudo().write({'expires_on': utc_today() - timedelta(days=1),
                          'starts_on': utc_today() - timedelta(days=30)})
        lic.action_resume()
        self.assertEqual(lic.state, 'expired')

    def test_renew_rules(self):
        lic, _s = self.make_license(plan=self.plan_trial)
        with self.assertRaises(UserError):
            lic.action_renew()                                # not started
        lic.action_activate()
        old = lic.expires_on
        lic.action_renew(days=30)
        self.assertEqual(lic.expires_on, old + timedelta(days=30))   # stacks on the running term
        lic.sudo().write({'starts_on': utc_today() - timedelta(days=40),
                          'expires_on': utc_today() - timedelta(days=5), 'state': 'expired'})
        lic.action_renew(days=10)
        self.assertEqual((lic.state, lic.expires_on), ('active', utc_today() + timedelta(days=10)))
        lic.action_renew()                                    # default = licence duration
        self.assertEqual(lic.expires_on, utc_today() + timedelta(days=10 + 14))
        with self.assertRaises(UserError):
            lic.action_renew(days=99999)

    def test_expiry_cron_and_lazy_sync(self):
        a, _s = self.make_license(start=True)
        b, _s = self.make_license(start=True)
        for lic in (a, b):
            lic.sudo().write({'starts_on': utc_today() - timedelta(days=9),
                              'expires_on': utc_today() - timedelta(days=1)})
        keep, _s = self.make_license(start=True)
        self.assertEqual(self.License._cron_expire_licenses() >= 2, True)
        self.assertEqual((a.state, b.state, keep.state), ('expired', 'expired', 'active'))
        self.assertIn('expired', a.log_ids.mapped('event'))
        # lazy path used by the API, independent of the cron
        c, _s = self.make_license(start=True)
        c.sudo().write({'starts_on': utc_today() - timedelta(days=9),
                        'expires_on': utc_today() - timedelta(days=1)})
        c._sync_expiry()
        self.assertEqual(c.state, 'expired')

    def test_reissue_invalidates_old_serial(self):
        lic, old = self.make_license(start=True)
        old_hash = lic.sudo().serial_hash
        res = lic.action_reissue_serial()
        wiz = self.env['secure.guard.license.generate.wizard'].browse(res['res_id'])
        new = wiz.serials_text
        self.assertNotEqual(new, old)
        self.assertNotEqual(lic.sudo().serial_hash, old_hash)
        self.assertEqual(lic.serial_generation, 2)
        with self.assertRaises(Exception) as cm:
            self.svc._find_license(self.company, old)
        self.assertEqual(cm.exception.code, 'sg.license.invalid')
        self.assertEqual(self.svc._find_license(self.company, new), lic)

    def test_unlink_only_for_unused_drafts(self):
        lic, _s = self.make_license()
        lic.unlink()
        used, serial = self.make_license(start=True)
        with self.assertRaises(UserError):
            used.unlink()

    # ---- log
    def test_log_is_immutable_chained_and_tamper_evident(self):
        lic, _s = self.make_license(start=True)
        lic.action_suspend(reason='r')
        lic.action_resume()
        events = lic.log_ids.sorted('id').mapped('event')
        self.assertEqual(events, ['generated', 'activated', 'suspended', 'resumed'])
        ok, bad = self.env['secure.guard.license.log']._verify_chain_for(lic)
        self.assertTrue(ok)
        entry = lic.log_ids.sorted('id')[1]
        with self.assertRaises(AccessError):
            entry.write({'note': 'edited'})
        with self.assertRaises(AccessError):
            entry.sudo().unlink()
        with self.assertRaises(AccessError):
            self.env['secure.guard.license.log'].with_user(self.manager).create(
                {'license_id': lic.id, 'event': 'renewed', 'at': '2026-01-01 00:00:00',
                 'actor_type': 'user'})
        # direct database tampering is detected
        self.env.cr.execute("UPDATE secure_guard_license_log SET note = 'forged' WHERE id = %s",
                            [entry.id])
        entry.invalidate_recordset()
        ok, bad = self.env['secure.guard.license.log']._verify_chain_for(lic)
        self.assertEqual((ok, bad), (False, entry.id))
        res = lic.action_verify_log_chain()
        self.assertEqual(res['params']['type'], 'danger')


def ENV_HMAC():
    from .common import ENV_KEYS
    return ENV_KEYS['SG_LICENSE_HMAC_KEY']
