# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from .common import DeviceCommon


@tagged('post_install', '-at_install')
class TestDeviceRegistry(DeviceCommon):

    def test_registration_creates_a_pending_device(self):
        dev, act, res = self.agent('pc-1')
        rec = self.device_for(act)
        self.assertEqual(rec.state, 'pending')
        self.assertEqual(rec.display_status, 'pending')
        self.assertTrue(rec.code.startswith('DEV-'))
        self.assertEqual(rec.public_ip, '203.0.113.9')       # the address the server saw
        self.assertTrue(rec.registered_at and rec.last_connection)
        self.assertEqual(rec.agent_version, '1.0.0')
        self.assertEqual(rec.os, 'Windows 11')
        self.assertEqual(rec.company_id, self.company)
        self.assertEqual(res['state'], 'pending')
        self.assertTrue(res['created'])
        self.assertEqual(self.log_events(rec), ['registered'])

    def test_office_is_suggested_never_applied(self):
        _dev, act, _res = self.agent('pc-2', ip='203.0.113.77')
        rec = self.device_for(act)
        self.assertEqual(rec.suggested_office_id, self.office)
        self.assertFalse(rec.office_id)

    def test_owner_must_assign_employee_and_office_before_approval(self):
        _dev, act, _res = self.agent('pc-3')
        rec = self.device_for(act)
        with self.assertRaises(UserError):
            rec.with_user(self.owner).action_approve()
        rec.sudo().write({'office_id': self.office.id})
        with self.assertRaises(UserError):
            rec.with_user(self.owner).action_approve()
        rec.with_user(self.dmanager).employee_id = self.employee
        rec.with_user(self.owner).action_approve()
        self.assertEqual(rec.state, 'approved')
        self.assertEqual(rec.decided_by, self.owner)
        self.assertEqual(rec.department_id, self.employee.department_id)

    def test_requirement_can_be_switched_off(self):
        self.company.sg_device_require_assignment = False
        _dev, act, _res = self.agent('pc-4')
        rec = self.device_for(act)
        rec.with_user(self.owner).action_approve()
        self.assertEqual(rec.state, 'approved')

    def test_only_the_owner_can_grant_collection(self):
        _dev, act, rec = self.approved_agent('pc-5')
        rec.with_user(self.dmanager).write({'office_id': self.office.id})   # allowed
        rec.sudo().state = 'pending'
        for user in (self.dmanager, self.dviewer):
            with self.assertRaises(AccessError):
                rec.with_user(user).action_approve()
        rec.sudo().state = 'suspended'
        with self.assertRaises(AccessError):
            rec.with_user(self.dmanager).action_resume()

    def test_manager_can_suspend_viewer_cannot(self):
        _dev, _act, rec = self.approved_agent('pc-6')
        with self.assertRaises(AccessError):
            rec.with_user(self.dviewer)._transition('suspend', 'nope')
        rec.with_user(self.dmanager)._transition('suspend', 'investigating')
        self.assertEqual(rec.state, 'suspended')
        self.assertEqual(rec.state_reason, 'investigating')

    def test_reason_is_mandatory(self):
        _dev, _act, rec = self.approved_agent('pc-7')
        for action in ('suspend', 'revoke'):
            with self.assertRaises(UserError):
                rec.with_user(self.owner)._transition(action, '   ')
        self.assertEqual(rec.state, 'approved')

    def test_illegal_transitions_are_refused(self):
        _dev, _act, rec = self.approved_agent('pc-8')
        with self.assertRaises(UserError):
            rec.with_user(self.owner).action_approve()          # already approved
        with self.assertRaises(UserError):
            rec.with_user(self.owner).action_resume()           # not suspended
        with self.assertRaises(UserError):
            rec.with_user(self.owner).action_reinstate()        # not revoked

    def test_reject_ends_the_installation(self):
        _dev, act, _res = self.agent('pc-9')
        rec = self.device_for(act)
        rec.with_user(self.owner)._transition('reject', 'not ours')
        self.assertEqual(rec.state, 'revoked')
        self.assertEqual(act.state, 'revoked')

    def test_revoke_then_reinstate_goes_back_to_pending(self):
        dev, act, rec = self.approved_agent('pc-10')
        rec.with_user(self.owner)._transition('revoke', 'lost laptop')
        self.assertEqual((rec.state, act.state), ('revoked', 'revoked'))
        rec.with_user(self.owner).action_reinstate()
        self.assertEqual(rec.state, 'pending')       # never straight back to approved
        # The old installation stays dead; the PC must enrol again and be approved again.
        self.assertEqual(act.state, 'revoked')
        dev2, act2, _r = self.agent('pc-10')          # same fingerprint -> same registry row
        self.assertEqual(self.device_for(act2), rec)
        self.assertEqual(rec.state, 'pending')

    def test_decision_log_and_chain(self):
        _dev, _act, rec = self.approved_agent('pc-11')
        rec.with_user(self.owner)._transition('suspend', 'audit')
        rec.with_user(self.owner).action_resume()
        events = self.log_events(rec)
        for want in ('registered', 'office_assigned', 'employee_assigned', 'approved',
                     'suspended', 'resumed'):
            self.assertIn(want, events)
        ok, bad = self.env['secure.guard.device.log']._verify_chain_for(rec)
        self.assertTrue(ok, bad)

    def test_log_tampering_is_detected(self):
        _dev, _act, rec = self.approved_agent('pc-12')
        log = self.env['secure.guard.device.log'].sudo().search([('device_id', '=', rec.id)],
                                                                order='id')[1]
        self.env.cr.execute("UPDATE secure_guard_device_log SET note = 'edited' WHERE id = %s",
                            [log.id])
        self.env.invalidate_all()
        ok, bad = self.env['secure.guard.device.log']._verify_chain_for(rec)
        self.assertFalse(ok)
        self.assertEqual(bad, log.id)

    def test_log_and_registry_are_immutable_through_the_orm(self):
        _dev, _act, rec = self.approved_agent('pc-13')
        log = self.env['secure.guard.device.log'].sudo().search([('device_id', '=', rec.id)],
                                                                limit=1)
        with self.assertRaises(AccessError):
            log.write({'note': 'x'})
        with self.assertRaises(AccessError):
            log.unlink()
        with self.assertRaises(UserError):
            rec.sudo().unlink()
        with self.assertRaises(AccessError):
            self.env['secure.guard.device.log'].with_user(self.owner).create({})

    def test_system_fields_cannot_be_written_by_users(self):
        _dev, _act, rec = self.approved_agent('pc-14')
        for field, value in (('state', 'approved'), ('public_ip', '1.1.1.1'),
                             ('policy_version', 9), ('agent_version', '9.9.9')):
            with self.assertRaises(AccessError, msg=field):
                rec.with_user(self.owner).write({field: value})
        with self.assertRaises(AccessError):
            self.Device.with_user(self.owner).create({'name': 'x', 'license_device_id': 1})

    def test_other_tenant_cannot_see_or_decide(self):
        _dev, _act, rec = self.approved_agent('pc-15')
        self.assertFalse(self.Device.with_user(self.owner2).search([('id', '=', rec.id)]))
        with self.assertRaises(AccessError):
            rec.with_user(self.owner2).read(['name'])
        with self.assertRaises(AccessError):
            rec.with_user(self.owner2)._transition('revoke', 'x')

    def test_viewer_is_read_only(self):
        _dev, _act, rec = self.approved_agent('pc-16')
        self.assertEqual(rec.with_user(self.dviewer).name, rec.name)
        with self.assertRaises(AccessError):
            rec.with_user(self.dviewer).write({'note': 'x'})

    def test_offline_cron(self):
        from datetime import timedelta
        from odoo import fields
        _dev, _act, rec = self.approved_agent('pc-17')
        rec.sudo().write({'presence': 'online', 'last_connection': fields.Datetime.now()})
        self.Device._cron_mark_offline()
        self.assertEqual(rec.presence, 'online')
        rec.sudo().last_connection = fields.Datetime.now() - timedelta(seconds=900)
        self.Device._cron_mark_offline()
        self.assertEqual((rec.presence, rec.display_status), ('offline', 'offline'))
        self.assertEqual(rec.state, 'approved')                # offline is a display status

    def test_company_settings_are_validated(self):
        from odoo.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.company.sg_agent_heartbeat_seconds = 5
        with self.assertRaises(ValidationError):
            self.company.write({'sg_agent_heartbeat_seconds': 120,
                                'sg_agent_offline_after_seconds': 150})

    def test_office_rules(self):
        from odoo.exceptions import ValidationError
        Office = self.env['secure.guard.office']
        with self.assertRaises(ValidationError):
            Office.create({'name': 'Bad', 'public_ip_ranges': 'not-an-ip'})
        with self.assertRaises(ValidationError):
            Office.create({'name': 'Private', 'public_ip_ranges': '192.168.1.0/24'})
        self.assertEqual(Office.suggest_for_ip(self.company, '203.0.113.5'), self.office)
        self.assertFalse(Office.suggest_for_ip(self.company, '10.1.1.1'))
        self.assertFalse(Office.suggest_for_ip(self.company2, '203.0.113.5'))
