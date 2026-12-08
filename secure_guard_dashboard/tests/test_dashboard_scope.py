# -*- coding: utf-8 -*-
"""Odoo integration tests for Phase 09 (WRITTEN, NOT RUN - no Odoo where this phase was built).
Run:  odoo -d <db> -i secure_guard_dashboard --test-tags /secure_guard_dashboard --stop-after-init

Proves: a team lead / employee sees only their own people through the dashboard AND through
plain ORM searches, nobody sees another company, exports obey the same rules and are audited,
owner actions keep their role checks, the audit log is immutable."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import new_test_user, tagged

from odoo.addons.secure_guard_monitoring.tests.common import MonitorCommon


@tagged('post_install', '-at_install', 'secure_guard_dashboard')
class TestDashboardScope(MonitorCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Dept, Emp = cls.env['hr.department'], cls.env['hr.employee']
        cls.dept_a = Dept.create({'name': 'Sales'})
        cls.dept_b = Dept.create({'name': 'Finance'})
        users = dict(company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.lead = new_test_user(cls.env, login='sg_lead',
                                 groups='base.group_user,secure_guard_reports.group_report_team', **users)
        cls.worker = new_test_user(cls.env, login='sg_worker',
                                   groups='base.group_user,secure_guard_reports.group_report_self', **users)
        cls.nobody = new_test_user(cls.env, login='sg_nobody', groups='base.group_user', **users)
        cls.boss = new_test_user(cls.env, login='sg_boss',
                                 groups='base.group_user,secure_guard_dashboard.group_dashboard_owner', **users)
        lead_emp = Emp.create({'name': 'Lead', 'user_id': cls.lead.id, 'department_id': cls.dept_a.id})
        cls.dept_a.manager_id = lead_emp
        cls.emp_a = Emp.create({'name': 'Amina', 'department_id': cls.dept_a.id, 'user_id': cls.worker.id})
        cls.emp_b = Emp.create({'name': 'Bilal', 'department_id': cls.dept_b.id})
        cls.dev_a = cls._device(cls, 'pc-a', cls.emp_a)
        cls.dev_b = cls._device(cls, 'pc-b', cls.emp_b)
        now = fields.Datetime.now() - timedelta(minutes=5)
        for dev, emp, dept in ((cls.dev_a, cls.emp_a, cls.dept_a), (cls.dev_b, cls.emp_b, cls.dept_b)):
            cls.env['secure.guard.monitor.activity'].sudo().create({
                'device_id': dev.id, 'employee_id': emp.id, 'department_id': dept.id,
                'event_uid': 'act-%s' % dev.id, 'occurred_at': now, 'state': 'active',
                'duration_seconds': 600})

    def _device(self, name, employee):
        ld = self.env['secure.guard.license.device'].sudo().create({
            'name': name, 'license_id': self.lic.id, 'fingerprint_hash': name * 8,
            'employee_id': employee.id})
        return self.env['secure.guard.device'].sudo().create({
            'name': name, 'license_device_id': ld.id, 'state': 'approved', 'presence': 'online',
            'last_connection': fields.Datetime.now()})

    def dash(self, user):
        return self.env['secure.guard.dashboard'].with_user(user)

    # ------------------------------------------------------------------ scoping
    def test_team_lead_sees_only_own_department(self):
        devs = self.env['secure.guard.device'].with_user(self.lead).search([])
        self.assertEqual(devs, self.dev_a)
        rows = self.env['secure.guard.monitor.activity'].with_user(self.lead).search([])
        self.assertEqual(rows.mapped('employee_id'), self.emp_a)
        summary = self.dash(self.lead).get_summary({})
        self.assertEqual(summary['caps']['scope'], 'team')
        total = [c for c in summary['cards'] if c['key'] == 'total'][0]
        self.assertEqual(total['value'], 1)

    def test_team_lead_cannot_open_other_employee(self):
        with self.assertRaises(AccessError):
            self.dash(self.lead).get_employee_detail(self.emp_b.id, {})
        self.assertTrue(self.dash(self.lead).get_employee_detail(self.emp_a.id, {})['employee'])

    def test_team_lead_has_no_screenshots_or_licences(self):
        caps = self.dash(self.lead)._caps()
        self.assertFalse(caps['screenshots'] or caps['licenses'] or caps['is_owner'])
        with self.assertRaises(AccessError):
            self.dash(self.lead).get_drilldown('licenses_active', {})
        with self.assertRaises(AccessError):
            self.dash(self.lead).export_csv('screenshots', {})

    def test_employee_sees_only_self(self):
        rows = self.env['secure.guard.monitor.activity'].with_user(self.worker).search([])
        self.assertEqual(rows.mapped('employee_id'), self.emp_a)
        with self.assertRaises(AccessError):
            self.dash(self.worker).get_employee_detail(self.emp_b.id, {})

    def test_plain_user_sees_nothing(self):
        with self.assertRaises(AccessError):
            self.env['secure.guard.monitor.activity'].with_user(self.nobody).search([])
        self.assertFalse(self.dash(self.nobody)._caps()['devices'])
        self.assertTrue(self.dash(self.nobody).get_devices({}).get('denied'))

    def test_owner_sees_everyone_but_not_screenshots(self):
        devs = self.env['secure.guard.device'].with_user(self.boss).search([])
        self.assertEqual(devs, self.dev_a | self.dev_b)
        self.assertFalse(self.dash(self.boss)._caps()['screenshots'])

    def test_other_company_is_invisible(self):
        other = self.company2
        intruder = new_test_user(self.env, login='sg_intruder', company_id=other.id,
                                 company_ids=[(6, 0, other.ids)],
                                 groups='base.group_user,secure_guard_dashboard.group_dashboard_owner')
        self.assertFalse(self.env['secure.guard.device'].with_user(intruder).search([]))
        self.assertEqual(self.dash(intruder).get_devices({})['total'], 0)

    # ------------------------------------------------------------------ filters are not injectable
    def test_hostile_filters_are_neutralised(self):
        f = {'employee_id': '1 OR 1=1', 'department_id': [1], 'app': "x') OR ('1'='1", 'preset': {'a': 1}}
        res = self.dash(self.boss).get_summary(f)
        self.assertIsNone(res['filters']['employee_id'])
        self.assertEqual(self.dash(self.boss).get_devices(f, {'sort': 'name; drop table x'})['total'], 2)

    # ------------------------------------------------------------------ export + audit
    def test_export_is_scoped_formula_safe_and_audited(self):
        self.dev_a.sudo().write({'name': '=cmd|calc'})
        data, name, count = self.dash(self.boss).export_csv('devices', {})
        text = data.decode('utf-8')
        self.assertIn("'=cmd|calc", text)
        self.assertEqual(count, 2)
        lead_data, _n, lead_count = self.dash(self.lead).export_csv('devices', {})
        self.assertEqual(lead_count, 1)
        audit = self.env['secure.guard.dashboard.audit'].sudo().search([('action', '=', 'export')])
        self.assertEqual(len(audit), 2)
        self.assertNotIn('Amina', ''.join(audit.mapped('filters') or ['']))

    def test_audit_is_immutable_and_owner_only(self):
        self.dash(self.boss).get_employee_detail(self.emp_a.id, {})
        entry = self.env['secure.guard.dashboard.audit'].with_user(self.boss).search([])[:1]
        self.assertEqual(entry.action, 'employee_view')
        with self.assertRaises(AccessError):
            entry.write({'summary': 'x'})
        with self.assertRaises(AccessError):
            entry.unlink()
        with self.assertRaises(AccessError):
            self.env['secure.guard.dashboard.audit'].with_user(self.lead).search([])

    # ------------------------------------------------------------------ owner actions
    def test_manager_cannot_approve_from_dashboard(self):
        pending = self.dev_a.sudo()
        pending.state = 'pending'
        with self.assertRaises(AccessError):
            self.dash(self.dmanager).device_action(pending.id, 'approve')
        self.dash(self.boss).device_action(pending.id, 'approve')
        self.assertEqual(pending.state, 'approved')

    def test_reason_actions_open_the_existing_wizard(self):
        res = self.dash(self.boss).device_action(self.dev_a.id, 'suspend')
        self.assertEqual(res['action']['res_model'], 'secure.guard.device.reason.wizard')
        with self.assertRaises(Exception):
            self.dash(self.boss).device_action(self.dev_a.id, 'delete')

    def test_drilldown_matches_card(self):
        act = self.dash(self.boss).get_drilldown('devices_online', {})
        self.assertEqual(self.env['secure.guard.device'].with_user(self.boss).search_count(act['domain']), 2)
