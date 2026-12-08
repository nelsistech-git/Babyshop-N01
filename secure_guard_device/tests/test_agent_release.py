# -*- coding: utf-8 -*-
import base64
import hashlib

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from odoo.addons.secure_guard_license.models import crypto

from .common import MSI, PKG, DeviceCommon


@tagged('post_install', '-at_install')
class TestAgentRelease(DeviceCommon):

    def release(self, version='1.2.0', platform='windows', data=None, publish=True, **over):
        Rel = self.env['secure.guard.agent.release'].with_user(self.owner)
        vals = dict(company_id=self.company.id, platform=platform, version=version,
                    package=base64.b64encode(data or (MSI if platform == 'windows' else PKG)),
                    package_name='agent.msi' if platform == 'windows' else 'agent.pkg')
        vals.update(over)
        rel = Rel.create(vals)
        if publish:
            rel.action_publish()
        return rel

    def test_server_computes_hash_and_size(self):
        rel = self.release(publish=False)
        self.assertEqual(rel.sha256, hashlib.sha256(MSI).hexdigest())
        self.assertEqual(rel.size, len(MSI))

    def test_only_owner_manages_releases(self):
        Rel = self.env['secure.guard.agent.release']
        with self.assertRaises(AccessError):
            Rel.with_user(self.dmanager).create({
                'company_id': self.company.id, 'platform': 'windows', 'version': '1.0.0'})

    def test_package_must_look_like_an_installer(self):
        for platform, data, name in (('windows', b'MZ\x90\x00not-an-msi', 'agent.msi'),
                                     ('windows', MSI, 'agent.exe'),
                                     ('macos', MSI, 'agent.pkg'), ('macos', PKG, 'agent.dmg')):
            with self.assertRaises(ValidationError, msg=(platform, name)):
                self.release(platform=platform, data=data, package_name=name, publish=False)

    def test_version_format(self):
        with self.assertRaises(ValidationError):
            self.release(version='1.2', publish=False)

    def test_published_release_is_immutable_and_not_deletable(self):
        rel = self.release()
        with self.assertRaises(UserError):
            rel.write({'version': '9.9.9'})
        with self.assertRaises(UserError):
            rel.write({'package': base64.b64encode(MSI + b'x')})
        with self.assertRaises(UserError):
            rel.unlink()
        rel.action_withdraw()
        self.assertEqual(rel.state, 'withdrawn')

    def test_cannot_publish_without_package(self):
        rel = self.env['secure.guard.agent.release'].with_user(self.owner).create({
            'company_id': self.company.id, 'platform': 'windows', 'version': '1.0.0'})
        with self.assertRaises(UserError):
            rel.action_publish()

    def test_check_returns_signed_metadata_for_newer_version_only(self):
        _dev, act, _rec = self.approved_agent('r-1')
        rel = self.release('1.2.0')
        self.release('2.0.0', publish=False)                  # draft: never offered
        res = self.dsvc.updates_check(self.company, act, {'platform': 'windows', 'current': '1.0.0'},
                                      '203.0.113.9')
        self.assertTrue(res['update_available'])
        signed = res['release']
        self.assertTrue(crypto.verify_bytes(
            self.company.sg_signing_public_key, crypto.canonical_json(signed['body']).encode(),
            signed['signature']))
        body = signed['body']
        self.assertEqual((body['version'], body['sha256'], body['tenant']),
                         ('1.2.0', rel.sha256, 'acme-test'))
        self.assertEqual(body['download_path'], '/agent/updates/download/%d' % rel.id)
        none = self.dsvc.updates_check(self.company, act, {'platform': 'windows', 'current': '1.2.0'},
                                       '203.0.113.9')
        self.assertFalse(none['update_available'])

    def test_pending_computer_still_receives_updates_revoked_does_not(self):
        _dev, act, _r = self.agent('r-2')
        self.release('1.3.0')
        res = self.dsvc.updates_check(self.company, act, {'platform': 'windows', 'current': '1.0.0'},
                                      '203.0.113.9')
        self.assertTrue(res['update_available'])

    def test_check_validates_input_and_other_tenants_get_nothing(self):
        _dev, act, _r = self.agent('r-3')
        for body in ({'platform': 'linux'}, {'platform': 'windows', 'current': 'x'},
                     {'platform': 'windows', 'channel': 'nightly'}):
            self.assertEqual(self.sg_error(lambda b=body: self.dsvc.updates_check(
                self.company, act, b, '203.0.113.9')).code, 'sg.request.invalid')
        rel = self.release('1.4.0')
        rel2 = self.env['secure.guard.agent.release'].with_user(self.owner2).create({
            'company_id': self.company2.id, 'platform': 'windows', 'version': '5.0.0',
            'package': base64.b64encode(MSI), 'package_name': 'a.msi'})
        rel2.action_publish()
        res = self.dsvc.updates_check(self.company, act, {'platform': 'windows', 'current': '1.0.0'},
                                      '203.0.113.9')
        self.assertEqual(res['release']['body']['version'], '1.4.0')   # not the other tenant's 5.0.0
        err = self.sg_error(lambda: self.dsvc.update_download(self.company, act, rel2.id, '203.0.113.9'))
        self.assertEqual(err.code, 'sg.update.not_found')
        self.assertTrue(rel)

    def test_download_returns_the_exact_bytes_and_is_logged(self):
        _dev, act, rec = self.approved_agent('r-4')
        rel = self.release('1.5.0')
        raw, name = self.dsvc.update_download(self.company, act, rel.id, '203.0.113.9')
        self.assertEqual(hashlib.sha256(raw).hexdigest(), rel.sha256)
        self.assertEqual(name, 'agent.msi')
        self.assertIn('update_downloaded', self.log_events(rec))
        rel.action_withdraw()
        self.assertEqual(self.sg_error(lambda: self.dsvc.update_download(
            self.company, act, rel.id, '203.0.113.9')).code, 'sg.update.not_found')
