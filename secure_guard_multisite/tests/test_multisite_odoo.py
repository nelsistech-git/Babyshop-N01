# -*- coding: utf-8 -*-
"""Odoo 17 tests for Phase 10. WRITTEN BUT NOT RUN in the delivery environment (no Odoo there):
    odoo-bin -d test_db -i secure_guard_multisite --test-tags /secure_guard_multisite --stop-after-init
"""
import base64
import json
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from odoo.addons.secure_guard_device.tests.common import DeviceCommon
from odoo.addons.secure_guard_license.models import crypto

NONCE = 'AAAAAAAAAAAAAAAAAAAAAA'


@tagged('post_install', '-at_install', 'secure_guard_multisite')
class TestMultisite(DeviceCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Dep = cls.env['secure.guard.deployment']
        cls.Conn = cls.env['secure.guard.connection']
        cls.msvc = cls.env['secure.guard.multisite.service']
        cls.company.sg_tenant_slug = cls.company.sg_tenant_slug or 'acme-ltd'
        cls.dep = cls.Dep.sudo().search([('company_id', '=', cls.company.id)]) or cls.Dep.sudo().create(
            {'company_id': cls.company.id, 'base_url': 'https://erp.acme.example'})
        cls.company._sg_ensure_signing_key()

    # -------------------------------------------------------------- deployment
    def test_deployment_id_is_random_unique_and_permanent(self):
        self.assertRegex(self.dep.deployment_id, r'^[0-9a-f-]{36}$')
        with self.assertRaises(AccessError):
            self.dep.with_user(self.owner).write({'deployment_id': 'x'})
        with self.assertRaises(UserError):
            self.dep.unlink()
        with self.assertRaises(UserError):
            self.dep.write({'company_id': self.company2.id})

    def test_server_address_must_be_https_site_root(self):
        for bad in ('http://erp.acme.example', 'https://u:p@erp.acme.example', 'https://erp.acme.example/odoo', 'erp'):
            with self.assertRaises(ValidationError, msg=bad):
                self.dep.base_url = bad
        self.dep.base_url = 'HTTPS://ERP.Acme.Example:443'
        self.assertEqual(self.dep.base_url, 'https://erp.acme.example')

    def test_moving_requires_prior_announcement(self):
        with self.assertRaises(UserError):
            self.dep.base_url = 'https://new.acme.example'
        self.dep.successor_origins = 'https://new.acme.example'
        self.dep.base_url = 'https://new.acme.example'
        self.assertEqual(self.dep.base_url, 'https://new.acme.example')
        self.assertIn('https://erp.acme.example', self.dep.successor_origins)   # old stays authorised

    def test_only_owner_writes_and_viewer_reads(self):
        self.dep.with_user(self.dviewer).read(['base_url'])
        with self.assertRaises(AccessError):
            self.dep.with_user(self.dmanager).write({'note': 'x'})
        self.dep.with_user(self.owner).write({'note': 'ok'})

    def test_other_company_cannot_see_deployment(self):
        self.assertFalse(self.Dep.with_user(self.owner2).search([('id', '=', self.dep.id)]))

    def test_client_config_export_is_owner_only_and_secret_free(self):
        with self.assertRaises(AccessError):
            self.dep.with_user(self.dmanager).action_export_client_config()
        cfg = self.dep.client_config()
        self.assertEqual(cfg['browser']['deploymentId'], self.dep.deployment_id)
        self.assertNotIn(self.serial, json.dumps(cfg))

    # -------------------------------------------------------------- identity
    def test_identity_is_signed_with_tenant_key_and_echoes_nonce(self):
        doc = self.msvc.identity(self.company, NONCE, '198.51.100.1')
        self.assertTrue(crypto.verify_bytes(self.company.sg_signing_public_key,
                                            crypto.canonical_json(doc['body']).encode(), doc['signature']))
        b = doc['body']
        self.assertEqual((b['tenant'], b['nonce'], b['deployment_id']),
                         (self.company.sg_tenant_slug, NONCE, self.dep.deployment_id))
        self.assertEqual(b['allowed_origins'][0], self.dep.base_url)

    def test_identity_rejects_bad_nonce_and_rate_limits(self):
        err = self.sg_error(self.msvc.identity, self.company, 'short', '198.51.100.2')
        self.assertEqual(err.status, 400)
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_multisite.rl.identity', '2/300')
        self.msvc.identity(self.company, NONCE, '198.51.100.3'); self.msvc.identity(self.company, NONCE, '198.51.100.3')
        self.assertEqual(self.sg_error(self.msvc.identity, self.company, NONCE, '198.51.100.3').status, 429)

    def test_identity_not_ready_without_signing_key(self):
        c = self.company2
        c.sg_tenant_slug = 'other-co'
        self.Dep.sudo().create({'company_id': c.id, 'base_url': 'https://erp.other.example'})
        c.sudo().sg_signing_key_id = False
        self.assertEqual(self.sg_error(self.msvc.identity, c, NONCE, '198.51.100.4').status, 503)

    # -------------------------------------------------------------- connections
    def test_agent_heartbeat_creates_history_with_server_observed_ip(self):
        dev, act, rec = self.approved_agent('hist')
        self.dsvc.heartbeat(self.company, act, {'local_ips': ['192.168.1.20', '8.8.8.8']}, '203.0.113.50')
        rows = self.Conn.sudo().search([('device_id', '=', rec.id)])
        self.assertEqual(rows[:1].public_ip, '203.0.113.50')
        self.assertEqual(rows[:1].local_ips, '192.168.1.20')       # public address refused as "local"
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.50')
        self.assertEqual(len(self.Conn.sudo().search([('device_id', '=', rec.id), ('state', '=', 'open')])), 1)

    def test_address_change_rotates_row(self):
        dev, act, rec = self.approved_agent('rot')
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.60')
        self.dsvc.heartbeat(self.company, act, {}, '198.51.100.60')
        rows = self.Conn.sudo().search([('device_id', '=', rec.id)], order='id')
        self.assertEqual(rows.mapped('state')[-2:], ['ended', 'open'])
        self.assertEqual(rows[-1].ip_change, 'changed')

    def test_egress_mismatch_is_flagged_not_blocked(self):
        gw = self.env['secure.guard.vpn.gateway'].create({
            'name': 'HQ VPN', 'company_id': self.company.id, 'egress_ranges': '203.0.113.200',
            'state': 'active', 'office_ids': [(6, 0, self.office.ids)]})
        self.office.egress_policy = 'expected'
        dev, act, rec = self.approved_agent('egr')
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.77')           # still answered
        self.assertEqual(self.Conn.sudo().search([('device_id', '=', rec.id)], limit=1).egress, 'mismatch')
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.200')
        self.assertEqual(self.Conn.sudo().search([('device_id', '=', rec.id)], limit=1).egress, 'match')
        self.assertTrue(gw.recent_mismatch >= 1)

    def test_gateway_rejects_private_and_broad_ranges(self):
        for bad in ('10.0.0.0/24', '203.0.113.0/16'):
            with self.assertRaises(ValidationError):
                self.env['secure.guard.vpn.gateway'].create({'name': 'bad' + bad, 'company_id': self.company.id, 'egress_ranges': bad})
        with self.assertRaises(ValidationError):
            self.env['secure.guard.vpn.gateway'].create({'name': 'noaddr', 'company_id': self.company.id, 'state': 'active'})

    def test_history_is_immutable_and_isolated(self):
        dev, act, rec = self.approved_agent('imm')
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.81')
        row = self.Conn.sudo().search([('device_id', '=', rec.id)], limit=1)
        with self.assertRaises(AccessError):
            row.with_user(self.owner).write({'public_ip': '1.1.1.1'})
        with self.assertRaises(AccessError):
            row.with_user(self.owner).unlink()
        self.assertFalse(self.Conn.with_user(self.owner2).search([('id', '=', row.id)]))

    def test_housekeeping_closes_stale_and_applies_retention(self):
        dev, act, rec = self.approved_agent('hk')
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.91')
        row = self.Conn.sudo().search([('device_id', '=', rec.id)], limit=1)
        old = fields.Datetime.now() - timedelta(days=400)
        self.env.cr.execute('UPDATE secure_guard_connection SET last_seen_at=%s WHERE id=%s', [old, row.id])
        row.invalidate_recordset()
        self.Conn._cron_housekeeping()
        self.assertEqual(row.state, 'ended')
        self.env.cr.execute('UPDATE secure_guard_connection SET ended_at=%s WHERE id=%s', [old, row.id])
        self.Conn._cron_housekeeping()
        self.assertFalse(row.exists())

    # -------------------------------------------------------------- reassignment
    def test_device_reassign_needs_reason_and_same_company(self):
        dev, act, rec = self.approved_agent('rea')
        other_office = self.env['secure.guard.office'].create({'name': 'Foreign', 'company_id': self.company2.id})
        W = self.env['secure.guard.device.reassign.wizard'].with_user(self.dmanager)
        w = W.create({'device_id': rec.id, 'office_id': other_office.id, 'reason': 'moving the desk'})
        with self.assertRaises(ValidationError):
            w.action_apply()
        office2 = self.env['secure.guard.office'].create({'name': 'Chattogram', 'company_id': self.company.id})
        with self.assertRaises(UserError):
            W.create({'device_id': rec.id, 'office_id': office2.id, 'reason': 'x'}).action_apply()
        W.create({'device_id': rec.id, 'office_id': office2.id, 'employee_id': self.employee.id, 'reason': 'relocated to Chattogram'}).action_apply()
        self.assertEqual(rec.office_id, office2)
        hist = self.env['secure.guard.reassignment'].sudo().search([('device_id', '=', rec.id)])
        self.assertEqual(len(hist), 1)
        with self.assertRaises(AccessError):
            hist.write({'reason': 'edited'})

    def test_viewer_cannot_reassign(self):
        dev, act, rec = self.approved_agent('vw')
        with self.assertRaises(AccessError):
            self.env['secure.guard.device.reassign.wizard'].with_user(self.dviewer).create(
                {'device_id': rec.id, 'office_id': self.office.id, 'reason': 'should not work'}).action_apply()

    def test_license_reassign_checks_company_state_and_limits(self):
        dev, act, rec = self.approved_agent('lic')
        lic2, _s = self.License.generate([{'company_id': self.company.id, 'plan_id': self.plan_annual.id}])[0]
        W = self.env['secure.guard.license.reassign.wizard']
        with self.assertRaises(UserError):                               # draft target
            W.with_user(self.owner).create({'license_device_id': act.device_id.id, 'to_license_id': lic2.id, 'reason': 'rebalancing'}).action_apply()
        lic2.action_activate()
        with self.assertRaises(AccessError):                             # manager is not enough
            W.with_user(self.dmanager).create({'license_device_id': act.device_id.id, 'to_license_id': lic2.id, 'reason': 'rebalancing'}).action_apply()
        W.with_user(self.owner).create({'license_device_id': act.device_id.id, 'to_license_id': lic2.id, 'reason': 'rebalancing licences'}).action_apply()
        self.assertEqual(act.device_id.license_id, lic2); self.assertEqual(act.license_id, lic2)
        self.assertIn('device_assigned', self.events(lic2))
        foreign, _s = self.License.generate([{'company_id': self.company2.id, 'plan_id': self.plan_annual.id}])[0]
        foreign.action_activate()
        with self.assertRaises(ValidationError):
            W.with_user(self.owner).create({'license_device_id': act.device_id.id, 'to_license_id': foreign.id, 'reason': 'cross tenant'})._check_target()

    def test_license_reassign_respects_installation_limit(self):
        dev, act, rec = self.approved_agent('lim')
        lic2, _s = self.License.generate([{'company_id': self.company.id, 'plan_id': self.plan_annual.id}])[0]
        lic2.action_activate(); lic2.max_agent = 0
        with self.assertRaises(UserError):
            self.env['secure.guard.license.reassign.wizard'].with_user(self.owner).create(
                {'license_device_id': act.device_id.id, 'to_license_id': lic2.id, 'reason': 'limit check'}).action_apply()

    # -------------------------------------------------------------- diagnostics
    def test_server_diagnostics_never_expose_secrets(self):
        checks = self.dep.run_diagnostics()
        text = json.dumps(checks)
        self.assertNotIn(self.company.sg_signing_public_key, text)
        self.assertNotIn(self.serial, text)
        self.assertIn(self.dep.last_check_status, ('ok', 'info', 'warn', 'fail'))

    def test_device_connection_diagnostics(self):
        dev, act, rec = self.approved_agent('dg')
        self.dsvc.heartbeat(self.company, act, {}, '203.0.113.99')
        ids = {c['id'] for c in rec.connection_diagnostics()}
        self.assertTrue({'seen', 'ip', 'office', 'license'} <= ids)
