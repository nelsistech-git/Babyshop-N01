# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from .common import ALL_TOGGLES, MonitorCommon

APP = {'process_name': 'a.exe', 'duration_seconds': 60}


@tagged('post_install', '-at_install')
class TestMonitoringAccess(MonitorCommon):

    def test_only_an_owner_can_turn_a_category_on_and_a_manager_can_turn_it_off(self):
        _dev, _act, rec = self.approved_agent('a-1')
        with self.assertRaises(AccessError):
            rec.with_user(self.dmanager).write({'mon_app_usage': True})
        rec.with_user(self.owner).write({'mon_app_usage': True})
        rec.with_user(self.dmanager).write({'mon_app_usage': False})
        self.assertFalse(rec.mon_app_usage)
        self.assertIn('monitoring_changed', self.log_events(rec))

    def test_viewer_cannot_change_anything(self):
        _dev, _act, rec = self.approved_agent('a-2')
        with self.assertRaises(AccessError):
            rec.with_user(self.dviewer).write({'mon_app_usage': True})

    def test_acknowledgement_fields_cannot_be_forged_by_a_user(self):
        _dev, _act, rec = self.approved_agent('a-3')
        with self.assertRaises(AccessError):
            rec.with_user(self.owner).write({'mon_notice_acked_version': 99})

    def test_manager_panic_button(self):
        _dev, _act, rec = self.monitored_agent('a-4')
        rec.with_user(self.dmanager).action_mon_disable_all()
        self.assertFalse(any(rec[f] for f in ALL_TOGGLES))

    def test_activity_data_needs_the_activity_role(self):
        dev, act, rec = self.monitored_agent('a-5')
        self.send(act, [self.ev(1, 'app_usage', APP)])
        App = self.env['secure.guard.monitor.app.usage']
        self.assertEqual(len(App.with_user(self.owner).search([])), 1)
        self.assertEqual(len(App.with_user(self.act_viewer).search([])), 1)
        for user in (self.dmanager, self.dviewer):
            with self.assertRaises(AccessError):
                App.with_user(user).search([])

    def test_other_company_sees_nothing(self):
        _dev, act, rec = self.monitored_agent('a-6')
        self.send(act, [self.ev(1, 'app_usage', APP)])
        self.assertFalse(self.env['secure.guard.monitor.app.usage'].with_user(self.owner2).search([]))
        self.assertFalse(self.env['secure.guard.monitor.notice'].with_user(self.owner2).search([]))
        self.assertFalse(self.env['secure.guard.monitor.notice.ack'].with_user(self.owner2).search([]))

    def test_events_cannot_be_edited_or_created_by_users(self):
        _dev, act, rec = self.monitored_agent('a-7')
        self.send(act, [self.ev(1, 'app_usage', APP)])
        row = self.env['secure.guard.monitor.app.usage'].sudo().search([('device_id', '=', rec.id)])
        with self.assertRaises(AccessError):
            row.with_user(self.owner).write({'duration_seconds': 1})
        with self.assertRaises(AccessError):
            self.env['secure.guard.monitor.app.usage'].with_user(self.owner).create({
                'device_id': rec.id, 'event_uid': 'x' * 20, 'occurred_at': '2026-01-01 00:00:00'})

    def test_published_notice_is_immutable_and_only_owners_publish(self):
        draft = self.Notice.with_user(self.owner).create({'company_id': self.company.id, 'body': 'x'})
        with self.assertRaises(AccessError):
            draft.with_user(self.dmanager).action_publish()
        draft.with_user(self.owner).action_publish()
        self.assertEqual((draft.state, draft.version), ('published', 1))
        with self.assertRaises(AccessError):
            draft.with_user(self.owner).write({'body': 'edited'})
        with self.assertRaises(AccessError):
            draft.with_user(self.owner).unlink()
        with self.assertRaises(UserError):
            draft.sudo().action_publish()

    def test_notice_versions_increase_per_company(self):
        a = self.publish_notice()
        b = self.publish_notice()
        self.assertEqual(b.version, a.version + 1)

    def test_acknowledgements_are_append_only(self):
        _dev, act, rec = self.monitored_agent('a-8')
        ack = self.env['secure.guard.monitor.notice.ack'].sudo().search([('device_id', '=', rec.id)])
        self.assertEqual((len(ack), ack.account, ack.employee_id), (1, 'ACME\\amina', self.employee))
        with self.assertRaises(AccessError):
            ack.write({'account': 'x'})
        with self.assertRaises(AccessError):
            ack.unlink()

    def test_company_settings_are_validated(self):
        for vals in ({'sg_mon_retention_days': 0}, {'sg_mon_sample_seconds': 1},
                     {'sg_mon_idle_threshold_seconds': 5}, {'sg_mon_domain_exclude': 'not a domain'}):
            with self.assertRaises(ValidationError):
                self.company.write(vals)
