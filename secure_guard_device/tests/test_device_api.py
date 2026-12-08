# -*- coding: utf-8 -*-
"""The device API over real HTTP (werkzeug server started by HttpCase)."""
import base64
import hashlib
import json
import os
from unittest.mock import patch

from odoo.tests.common import HttpCase, new_test_user, tagged

from odoo.addons.secure_guard_license.models import crypto
from odoo.addons.secure_guard_license.tests.common import ENV_KEYS, FakeDevice

from .common import MSI, OWNER

BASE = '/sg/api/v1'
FORBIDDEN = ('serial_hash', 'private', 'fingerprint_hash', 'password', 'public_key')


@tagged('post_install', '-at_install')
class TestDeviceApi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        patcher = patch.dict(os.environ, ENV_KEYS)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.env.cr.execute('DELETE FROM secure_guard_license_throttle')
        cls.company = cls.env.company
        cls.company.sg_tenant_slug = 'acme-test'
        cls.company.sg_device_require_assignment = False
        cls.env['ir.config_parameter'].sudo().set_param('secure_guard_license.allow_insecure_http', '1')
        cls.owner = new_test_user(cls.env, login='api_dev_owner', groups=OWNER,
                                  company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        plan = cls.env.ref('secure_guard_license.plan_annual')
        lic, cls.serial = cls.env['secure.guard.license'].generate([{
            'company_id': cls.company.id, 'plan_id': plan.id}])[0]
        lic.action_activate()

    def call(self, method, path, body=None, bearer=None, serial=None, tenant='acme-test'):
        h = {'X-SG-Tenant': tenant}
        if bearer:
            h['Authorization'] = 'Bearer ' + bearer
        if serial:
            h['X-SG-License'] = serial
        data = None
        if method == 'POST':
            h['Content-Type'] = 'application/json'
            data = json.dumps(body or {}).encode()
        res = self.url_open(BASE + path, data=data, headers=h)
        try:
            payload = res.json()
        except ValueError:
            payload = None
        self.assertNotIn('Traceback', res.text)
        if payload is not None:
            for key in FORBIDDEN:
                self.assertNotIn('"%s"' % key, res.text)
        return res, payload

    def enrol(self, label='api-pc'):
        dev = FakeDevice(label, product='agent')
        res, p = self.call('POST', '/license/activate', dev.activation_body(), serial=self.serial)
        self.assertEqual(res.status_code, 200, p)
        dev.install_id = p['device_id']
        res, c = self.call('POST', '/devices/auth/challenge', {'device_id': dev.install_id})
        res, t = self.call('POST', '/devices/auth/token', {
            'device_id': dev.install_id, 'nonce': c['nonce'], 'signature': dev.sign(c['nonce'])})
        return dev, t['access_token']

    def test_unauthenticated_calls_are_refused(self):
        for method, path in (('GET', '/devices/me'), ('POST', '/devices/register'),
                             ('POST', '/devices/me/heartbeat'), ('GET', '/devices/me/policy'),
                             ('GET', '/agent/updates/check?platform=windows')):
            res, p = self.call(method, path)
            self.assertEqual(res.status_code, 401, path)
            self.assertEqual(p['error']['code'], 'sg.device.auth_failed')

    def test_register_approve_and_collect(self):
        dev, token = self.enrol()
        res, p = self.call('POST', '/devices/register', dev.activation_body(), bearer=token)
        self.assertEqual((res.status_code, p['state']), (200, 'pending'), p)
        # nothing but a description is accepted while pending
        res, p = self.call('POST', '/devices/me/heartbeat', {}, bearer=token)
        self.assertEqual((res.status_code, p['error']['code']), (403, 'sg.device.not_approved'))
        res, p = self.call('GET', '/devices/me/policy', bearer=token)
        self.assertEqual(res.status_code, 403)
        # the owner approves
        rec = self.env['secure.guard.device'].sudo().search([('agent_install_id', '=', dev.install_id)])
        rec.with_user(self.owner).action_approve()
        res, p = self.call('POST', '/devices/me/heartbeat', {'app_version': '1.0.0'}, bearer=token)
        self.assertEqual((res.status_code, p['state']), (200, 'approved'), p)
        res, p = self.call('GET', '/devices/me/policy?have_version=0', bearer=token)
        self.assertEqual(res.status_code, 200, p)
        signed = p['policy']
        self.assertTrue(crypto.verify_bytes(
            self.company.sg_signing_public_key, crypto.canonical_json(signed['body']).encode(),
            signed['signature']))
        res, p = self.call('POST', '/devices/me/policy/ack', {'version': signed['body']['version']},
                           bearer=token)
        self.assertEqual(res.status_code, 200, p)

    def test_revoked_agent_learns_it_and_is_otherwise_locked_out(self):
        dev, token = self.enrol('api-pc-2')
        self.call('POST', '/devices/register', dev.activation_body(), bearer=token)
        rec = self.env['secure.guard.device'].sudo().search([('agent_install_id', '=', dev.install_id)])
        rec.with_user(self.owner)._transition('revoke', 'test')
        res, p = self.call('GET', '/devices/me', bearer=token)
        self.assertEqual((res.status_code, p['state']), (200, 'revoked'))
        res, p = self.call('POST', '/devices/me/heartbeat', {}, bearer=token)
        self.assertEqual(res.status_code, 401)

    def test_other_tenant_header_with_our_token_is_refused(self):
        dev, token = self.enrol('api-pc-3')
        self.env['res.company'].create({'name': 'Other', 'sg_tenant_slug': 'other-co'})
        res, p = self.call('GET', '/devices/me', bearer=token, tenant='other-co')
        self.assertIn(res.status_code, (401, 403))

    def test_download_streams_the_published_package(self):
        dev, token = self.enrol('api-pc-4')
        self.call('POST', '/devices/register', dev.activation_body(), bearer=token)
        rel = self.env['secure.guard.agent.release'].with_user(self.owner).create({
            'company_id': self.company.id, 'platform': 'windows', 'version': '3.0.0',
            'package': base64.b64encode(MSI), 'package_name': 'agent.msi'})
        rel.action_publish()
        res, p = self.call('GET', '/agent/updates/check?platform=windows&current=1.0.0', bearer=token)
        self.assertTrue(p['update_available'], p)
        path = p['release']['body']['download_path']
        res = self.url_open(BASE + path, headers={'X-SG-Tenant': 'acme-test',
                                                  'Authorization': 'Bearer ' + token})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(hashlib.sha256(res.content).hexdigest(), p['release']['body']['sha256'])
        self.assertEqual(res.headers['Content-Type'], 'application/octet-stream')
        self.assertEqual(res.headers['Cache-Control'], 'no-store')
