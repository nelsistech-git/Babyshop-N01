# -*- coding: utf-8 -*-
import os
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from ..models import crypto
from .common import ENV_KEYS, SGCommon


@tagged('post_install', '-at_install')
class TestAccessAndTenancy(SGCommon):

    def test_roles(self):
        lic, _s = self.make_license(start=True)
        L = self.License
        # viewer: read only
        self.assertEqual(L.with_user(self.viewer).search_count([('id', '=', lic.id)]), 1)
        with self.assertRaises(AccessError):
            lic.with_user(self.viewer).write({'label': 'x'})
        with self.assertRaises(AccessError):
            lic.with_user(self.viewer).action_suspend()
        with self.assertRaises(AccessError):
            L.with_user(self.viewer).generate([{'company_id': self.company.id,
                                               'plan_id': self.plan_annual.id}])
        # user without any Secure Guard group: no access at all
        with self.assertRaises(AccessError):
            L.with_user(self.outsider).search([])
        with self.assertRaises(AccessError):
            L.with_user(self.outsider).generate([{'company_id': self.company.id,
                                                 'plan_id': self.plan_annual.id}])
        # manager can run the lifecycle
        lic.with_user(self.manager).action_suspend(reason='audit')
        self.assertEqual(lic.state, 'suspended')
        lic.with_user(self.manager).action_resume()

    def test_protected_fields_not_writable_by_managers(self):
        lic, _s = self.make_license(start=True)
        for vals in ({'state': 'active'}, {'serial_hash': 'a' * 64}, {'public_id': 'b' * 32}):
            with self.assertRaises(AccessError):
                lic.with_user(self.manager).write(vals)

    def test_serial_hash_and_keys_unreadable_by_managers(self):
        lic, _s = self.make_license()
        with self.assertRaises(AccessError):
            lic.with_user(self.manager).serial_hash
        self.company._sg_ensure_signing_key()
        with self.assertRaises(AccessError):
            self.company.with_user(self.manager).sg_signing_private_key_enc

    def test_record_rules_isolate_companies(self):
        mine, _s = self.make_license(start=True)
        theirs, _s2 = self.make_license(company=self.company2, start=True)
        dev, _r = self.activate(_s, company=self.company)
        dev2, _r = self.activate(_s2, company=self.company2)
        for model in ('secure.guard.license', 'secure.guard.license.activation',
                      'secure.guard.license.device', 'secure.guard.license.log'):
            seen = self.env[model].with_user(self.manager).search([])
            self.assertTrue(seen, model)
            self.assertEqual(set(seen.mapped('company_id').ids), {self.company.id}, model)
        with self.assertRaises(AccessError):
            theirs.with_user(self.manager).read(['name'])
        with self.assertRaises(AccessError):
            theirs.with_user(self.manager).action_revoke()
        # and the other company's manager sees only theirs
        self.assertEqual(self.License.with_user(self.manager2).search([]).ids, theirs.ids)

    def test_serial_lookup_is_tenant_scoped(self):
        _lic, serial = self.make_license(start=True)
        self.assertTrue(self.svc._find_license(self.company, serial))
        with self.assertRaises(Exception) as cm:
            self.svc._find_license(self.company2, serial)       # right serial, wrong tenant
        self.assertEqual(cm.exception.code, 'sg.license.invalid')

    def test_tenant_slug_rules(self):
        c = self.company2
        for bad in ('Ab', 'UPPER', 'has space', '-lead', 'trail-', 'x' * 70):
            with self.assertRaises(ValidationError, msg=bad):
                c.sg_tenant_slug = bad
        with self.assertRaises(Exception):                       # unique
            with self.env.cr.savepoint():
                c.sg_tenant_slug = 'acme-test'
                c.flush_recordset()
        self.make_license(company=c)
        with self.assertRaises(UserError):                       # pinned once licences exist
            c.sg_tenant_slug = 'renamed-co'

    def test_signing_key_created_once_encrypted_and_roundtrips(self):
        c = self.company2
        self.assertFalse(c.sg_signing_key_id)
        c._sg_ensure_signing_key()
        key_id, pub = c.sg_signing_key_id, c.sg_signing_public_key
        c._sg_ensure_signing_key()
        self.assertEqual((c.sg_signing_key_id, c.sg_signing_public_key), (key_id, pub))  # no rotation
        self.assertEqual(key_id, crypto.key_id_for(pub))
        blob = c.sudo().sg_signing_private_key_enc
        self.assertTrue(blob.startswith('v1.'))
        der = c._sg_signing_private_der()
        sig = crypto.sign_bytes(der, b'hello')
        import base64
        self.assertTrue(crypto.verify_bytes(pub, b'hello', base64.b64encode(sig).decode()))
        # a different encryption key cannot open it; nor can another company's AAD
        with patch.dict(os.environ, {'SG_FIELD_ENCRYPTION_KEY': 'another-key-0123456789-abcdef-xx'}):
            with self.assertRaises(crypto.KeyConfigError):
                c._sg_signing_private_der()
        with self.assertRaises(crypto.KeyConfigError):
            crypto.unseal(c._sg_encryption_key(), blob, self.company._sg_aad())

    def test_button_requires_manager_and_slug(self):
        with self.assertRaises(AccessError):
            self.company.with_user(self.viewer).action_sg_generate_signing_key()
        blank = self.env['res.company'].create({'name': 'No slug'})
        with self.assertRaises(UserError):
            blank.action_sg_generate_signing_key()
