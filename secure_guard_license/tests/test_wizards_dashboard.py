# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from .common import SGCommon


@tagged('post_install', '-at_install')
class TestWizardsAndDashboard(SGCommon):

    def test_generate_wizard_flow_and_one_time_display(self):
        Wiz = self.env['secure.guard.license.generate.wizard']
        wiz = Wiz.with_user(self.manager).create({'plan_id': self.plan_annual.id, 'quantity': 3,
                                                  'label': 'Dhaka', 'activate_now': True})
        wiz._onchange_plan_id()
        res = wiz.action_generate()
        self.assertEqual(res['res_id'], wiz.id)
        serials = wiz.serials_text.splitlines()
        self.assertEqual(len(serials), 3)
        self.assertEqual(len(wiz.license_ids), 3)
        self.assertEqual(set(wiz.license_ids.mapped('state')), {'active'})
        self.assertEqual(set(wiz.license_ids.mapped('label')), {'Dhaka'})
        for s in serials:
            self.assertTrue(self.svc._find_license(self.company, s) in wiz.license_ids)
        wiz.action_close()
        self.assertFalse(wiz.serials_text)

    def test_generate_wizard_limits_and_permissions(self):
        Wiz = self.env['secure.guard.license.generate.wizard']
        wiz = Wiz.create({'plan_id': self.plan_annual.id, 'quantity': 0})
        with self.assertRaises(UserError):
            wiz.action_generate()
        wiz.quantity = 101
        with self.assertRaises(UserError):
            wiz.action_generate()
        wiz.quantity = 1
        with self.assertRaises(AccessError):
            wiz.with_user(self.viewer).action_generate()

    def test_purge_cron_scrubs_stale_serials(self):
        Wiz = self.env['secure.guard.license.generate.wizard']
        wiz = Wiz.create({'plan_id': self.plan_annual.id})
        wiz.action_generate()
        self.assertTrue(wiz.serials_text)
        wiz.flush_recordset()
        self.env.cr.execute("UPDATE secure_guard_license_generate_wizard SET create_date = %s WHERE id = %s",
                            [fields.Datetime.now() - timedelta(minutes=30), wiz.id])
        self.env['secure.guard.license.throttle']._cron_purge()
        wiz.invalidate_recordset()
        self.assertFalse(wiz.serials_text)

    def test_throttle_purge_removes_old_rows_only(self):
        T = self.env['secure.guard.license.throttle']
        T._hit('fresh', 60)
        T._hit('old', 60)
        self.env.cr.execute("UPDATE secure_guard_license_throttle SET window_start = %s WHERE key='old'",
                            [fields.Datetime.now() - timedelta(days=2)])
        T._cron_purge()
        self.env.cr.execute("SELECT key FROM secure_guard_license_throttle WHERE key IN ('fresh', 'old')")
        self.assertEqual([r[0] for r in self.env.cr.fetchall()], ['fresh'])
        self.assertEqual(T._hit('fresh', 60), 2)
        self.assertEqual(T._peek('fresh', 60)[0], 2)
        self.assertEqual(T._peek('absent', 60), (0, 0))

    def test_renew_wizard(self):
        lic, _s = self.make_license(plan=self.plan_trial, start=True)
        old = lic.expires_on
        Wiz = self.env['secure.guard.license.renew.wizard']
        wiz = Wiz.with_user(self.manager).with_context(default_license_id=lic.id).create({})
        self.assertEqual(wiz.extension_days, 14)
        self.assertEqual(wiz.new_expiry, old + timedelta(days=14))
        wiz.extension_days = 30
        wiz.action_renew()
        self.assertEqual(lic.expires_on, old + timedelta(days=30))

    def test_reason_wizard(self):
        lic, _s = self.make_license(start=True)
        Wiz = self.env['secure.guard.license.reason.wizard'].with_user(self.manager)
        Wiz.create({'license_id': lic.id, 'action': 'suspend', 'reason': 'billing'}).action_confirm()
        self.assertEqual((lic.state, lic.suspended_reason), ('suspended', 'billing'))
        lic.action_resume()
        Wiz.create({'license_id': lic.id, 'action': 'revoke', 'reason': 'abuse'}).action_confirm()
        self.assertEqual((lic.state, lic.revoked_reason), ('revoked', 'abuse'))
        with self.assertRaises(Exception):
            Wiz.create({'license_id': lic.id, 'action': 'revoke'})          # reason required

    def test_dashboard_counts_and_drilldown(self):
        base = self.env['secure.guard.license.dashboard'].with_user(self.manager).create({})
        b = {f: base[f] for f in ('active_count', 'expired_count', 'suspended_count', 'revoked_count',
                                  'draft_count', 'expiring_count', 'active_devices',
                                  'unassigned_devices', 'activations_7d')}
        a, sa = self.make_license(start=True)
        susp, _s = self.make_license(start=True)
        susp.action_suspend()
        rev, _s = self.make_license(start=True)
        rev.action_revoke()
        self.make_license()                                           # draft
        soon, _s = self.make_license(start=True)
        soon.sudo().write({'expires_on': fields.Date.today() + timedelta(days=5)})
        self.activate(sa)
        other, so = self.make_license(company=self.company2, start=True)   # must not be counted
        d = self.env['secure.guard.license.dashboard'].with_user(self.manager).create({})
        self.assertEqual(d.active_count - b['active_count'], 2)        # a and soon
        self.assertEqual(d.suspended_count - b['suspended_count'], 1)
        self.assertEqual(d.revoked_count - b['revoked_count'], 1)
        self.assertEqual(d.draft_count - b['draft_count'], 1)
        self.assertEqual(d.expiring_count - b['expiring_count'], 1)
        self.assertEqual(d.active_devices - b['active_devices'], 1)
        self.assertEqual(d.unassigned_devices - b['unassigned_devices'], 1)
        self.assertEqual(d.activations_7d - b['activations_7d'], 1)
        for name in ('active', 'expired', 'suspended', 'revoked', 'draft', 'expiring', 'devices',
                     'unassigned', 'browsers', 'agents', 'denied'):
            act = getattr(d, 'action_open_' + name)()
            self.assertEqual(act['type'], 'ir.actions.act_window')
            self.env[act['res_model']].with_user(self.manager).search(act['domain'])
        entry = self.env['secure.guard.license.dashboard'].with_user(self.manager).action_open_dashboard()
        self.assertEqual(entry['res_model'], 'secure.guard.license.dashboard')

    def test_every_view_and_menu_renders(self):
        views = {
            'secure.guard.license': ['tree', 'form', 'kanban', 'graph', 'pivot', 'search'],
            'secure.guard.license.plan': ['tree', 'form', 'search'],
            'secure.guard.license.activation': ['tree', 'form', 'search'],
            'secure.guard.license.device': ['tree', 'form', 'search'],
            'secure.guard.license.log': ['tree', 'form', 'search'],
            'secure.guard.license.dashboard': ['form'],
            'secure.guard.license.generate.wizard': ['form'],
            'secure.guard.license.renew.wizard': ['form'],
            'secure.guard.license.reason.wizard': ['form'],
        }
        for model, kinds in views.items():
            got = self.env[model].with_user(self.manager).get_views([(False, k) for k in kinds])
            self.assertEqual(set(got['views']), set(kinds), model)
        # managers see every menu; viewers don't see Generate License / Configuration
        Menu = self.env['ir.ui.menu']
        mgr = Menu.with_user(self.manager)._visible_menu_ids()
        vw = Menu.with_user(self.viewer)._visible_menu_ids()
        gen = self.env.ref('secure_guard_license.menu_sg_generate').id
        cfg = self.env.ref('secure_guard_license.menu_sg_config').id
        dash = self.env.ref('secure_guard_license.menu_sg_dashboard').id
        self.assertTrue({gen, cfg, dash} <= set(mgr))
        self.assertIn(dash, vw)
        self.assertFalse({gen, cfg} & set(vw))

    def test_company_form_extension_and_plans_seeded(self):
        got = self.env['res.company'].get_views([(False, 'form')])
        self.assertIn('sg_tenant_slug', got['views']['form']['arch'])
        codes = set(self.env['secure.guard.license.plan'].search([]).mapped('code'))
        self.assertTrue({'trial', 'monthly', 'annual', 'enterprise'} <= codes)
        types = set(self.env['secure.guard.license.plan'].search([]).mapped('license_type'))
        self.assertTrue({'trial', 'monthly', 'annual', 'enterprise'} <= types)
