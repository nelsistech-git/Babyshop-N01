# -*- coding: utf-8 -*-
from odoo.tests.common import tagged

from .common import ALL_TOGGLES, MonitorCommon

APP = {'process_name': 'chrome.exe', 'app_name': 'Google Chrome', 'duration_seconds': 120,
       'is_browser': True}


@tagged('post_install', '-at_install')
class TestMonitoringService(MonitorCommon):

    # ------------------------------------------------------------------ approval / notice gates
    def test_pending_computer_cannot_send_events_and_it_is_logged(self):
        _dev, act, _res = self.agent('m-1')
        rec = self.device_for(act)
        err = self.sg_error(lambda: self.send(act, [self.ev(1, 'app_usage', APP)]))
        self.assertEqual((err.code, err.status), ('sg.device.not_approved', 403))
        self.assertIn('upload_refused', self.log_events(rec))
        self.assertFalse(self.env['secure.guard.monitor.app.usage'].sudo().search([]))

    def test_nothing_is_permitted_by_default(self):
        _dev, act, rec = self.monitored_agent('m-2', toggles={}, notice=True, ack=True)
        res = self.send(act, [self.ev(1, 'app_usage', APP)])
        self.assertEqual(res['results'][0], {'event_id': 'evt0000000000001', 'status': 'rejected',
                                             'reason': 'category_disabled'})
        self.assertEqual(rec.sudo()._monitor_enabled_options(), {})

    def test_no_notice_no_categories(self):
        _dev, act, rec = self.monitored_agent('m-3', notice=False)
        self.assertEqual(rec.sudo()._monitor_enabled_options(), {})
        res = self.send(act, [self.ev(1, 'usb', {'action': 'connected', 'vendor_id': '0781',
                                                 'product_id': '5581', 'device_class': 'storage'})])
        self.assertEqual(res['results'][0]['reason'], 'category_disabled')

    def test_unacknowledged_notice_blocks_events_until_acknowledged(self):
        _dev, act, rec = self.monitored_agent('m-4', ack=False)
        self.assertEqual(rec.sudo()._monitor_enabled_options(), {})
        self.assertEqual(self.send(act, [self.ev(1, 'app_usage', APP)])['summary']['rejected'], 1)
        notice = self.Notice.sudo().search([('company_id', '=', self.company.id)], limit=1)
        self.msvc.notice_ack(self.company, act, {'notice_version': notice.version, 'account': 'ACME\\amina'},
                             '203.0.113.9')
        self.assertIn('app_usage', rec.sudo()._monitor_enabled_options())
        self.assertEqual(self.send(act, [self.ev(2, 'app_usage', APP)])['summary']['accepted'], 1)

    def test_company_may_waive_acknowledgement(self):
        self.company.sg_mon_require_ack = False
        self.addCleanup(setattr, self.company, 'sg_mon_require_ack', True)
        _dev, act, rec = self.monitored_agent('m-5', ack=False)
        self.assertIn('app_usage', rec.sudo()._monitor_enabled_options())

    def test_new_notice_version_needs_a_new_acknowledgement(self):
        _dev, act, rec = self.monitored_agent('m-6')
        self.assertIn('app_usage', rec.sudo()._monitor_enabled_options())
        self.publish_notice(body='Changed text')
        self.assertEqual(rec.sudo()._monitor_enabled_options(), {})

    def test_ack_of_an_old_notice_is_refused(self):
        _dev, act, rec = self.monitored_agent('m-7')
        self.publish_notice(body='v2')
        err = self.sg_error(lambda: self.msvc.notice_ack(
            self.company, act, {'notice_version': 1, 'account': 'x'}, '203.0.113.9'))
        self.assertEqual((err.code, err.status), ('sg.notice.outdated', 409))

    def test_ack_input_is_validated(self):
        _dev, act, _rec = self.monitored_agent('m-8')
        for body in ({'notice_version': '1'}, {'notice_version': True}, {'notice_version': 1, 'x': 1},
                     {'notice_version': 1, 'account': '\x00'}, {'notice_version': 1, 'account': 'a' * 200}):
            err = self.sg_error(lambda b=body: self.msvc.notice_ack(self.company, act, b, '203.0.113.9'))
            self.assertIn(err.code, ('sg.request.invalid', 'sg.notice.outdated'), body)

    # ------------------------------------------------------------------ notice document
    def test_signed_notice_document(self):
        from odoo.addons.secure_guard_license.models import crypto
        _dev, act, rec = self.monitored_agent('m-9')
        out = self.msvc.notice(self.company, act, {}, '203.0.113.9')
        signed = out['notice']
        self.assertTrue(crypto.verify_bytes(self.company.sg_signing_public_key,
                                            crypto.canonical_json(signed['body']).encode(), signed['signature']))
        self.assertEqual(signed['body']['device_id'], act.install_id)
        self.assertEqual(signed['body']['retention_days'], self.company.sg_mon_retention_days)
        self.assertEqual(out['acknowledged_version'], rec.mon_notice_acked_version)

    def test_no_notice_document_before_one_is_published(self):
        _dev, act, _rec = self.approved_agent('m-10')
        self.assertEqual(self.msvc.notice(self.company, act, {}, '203.0.113.9'), {'notice': None})

    # ------------------------------------------------------------------ policy
    def test_policy_lists_exactly_the_permitted_categories(self):
        dev, act, rec = self.monitored_agent('m-11', toggles={'mon_app_usage': True, 'mon_domain': True})
        self.company.sg_mon_domain_exclude = 'mybank.net\nwebmail.net'
        self.addCleanup(setattr, self.company, 'sg_mon_domain_exclude', False)
        body = self.msvc.policy(self.company, act, {}, '203.0.113.9')['policy']['body']
        cats = body['categories']
        self.assertTrue(cats['health']['enabled'] and cats['app_usage']['enabled'] and cats['domain']['enabled'])
        for name in ('session', 'activity', 'usb', 'network', 'alert', 'screenshot', 'camera'):
            self.assertFalse(cats[name]['enabled'], name)
        self.assertEqual(cats['domain']['exclude'], ['mybank.net', 'webmail.net'])
        self.assertEqual(body['notice_version'], 1)
        self.assertTrue(body['notice_ack_required'])

    def test_policy_version_changes_when_permissions_change(self):
        dev, act, rec = self.monitored_agent('m-12', toggles={'mon_app_usage': True})
        v1 = self.msvc.policy(self.company, act, {}, '203.0.113.9')['policy']['body']['version']
        rec.with_user(self.owner).write({'mon_usb': True})
        v2 = self.msvc.policy(self.company, act, {'have_version': v1}, '203.0.113.9')['policy']['body']['version']
        self.assertGreater(v2, v1)

    # ------------------------------------------------------------------ events
    def test_batch_accepts_each_kind_and_stores_a_snapshot(self):
        _dev, act, rec = self.monitored_agent('m-13')
        events = [
            self.ev(1, 'app_usage', APP),
            self.ev(2, 'domain', {'domain': 'docs.python.org', 'browser': 'firefox', 'visit_count': 4}),
            self.ev(3, 'activity', {'state': 'idle', 'duration_seconds': 600}, minutes_ago=30),
            self.ev(4, 'session', {'kind': 'lock', 'account': 'ACME\\amina'}),
            self.ev(5, 'usb', {'action': 'connected', 'vendor_id': '0781', 'product_id': '5581',
                               'device_class': 'storage', 'name': 'USB Flash Drive'}),
            self.ev(6, 'network', {'kind': 'connected', 'interface_type': 'wifi', 'local_ip': '192.168.1.20'}),
            self.ev(7, 'alert', {'code': 'disk_critical', 'severity': 'critical', 'message': 'C: 4% free'}),
        ]
        res = self.send(act, events, batch_id='batch-0000000001')
        self.assertEqual(res['summary'], {'accepted': 7, 'duplicate': 0, 'rejected': 0}, res)
        self.assertEqual(res['batch_id'], 'batch-0000000001')
        app = self.env['secure.guard.monitor.app.usage'].sudo().search([('device_id', '=', rec.id)])
        self.assertEqual((app.process_name, app.duration_seconds, app.is_browser), ('chrome.exe', 120, True))
        self.assertEqual((app.employee_id, app.office_id), (self.employee, self.office))
        self.assertEqual(self.env['secure.guard.monitor.event'].sudo().search_count([('device_id', '=', rec.id)]), 4)
        self.assertTrue(rec.mon_last_event_at)

    def test_duplicates_are_recognised_across_and_within_batches(self):
        _dev, act, rec = self.monitored_agent('m-14')
        e = self.ev(1, 'app_usage', APP)
        first = self.send(act, [e, e])
        self.assertEqual([r['status'] for r in first['results']], ['accepted', 'duplicate'])
        again = self.send(act, [e, self.ev(2, 'app_usage', APP)])
        self.assertEqual([r['status'] for r in again['results']], ['duplicate', 'accepted'])
        self.assertEqual(self.env['secure.guard.monitor.app.usage'].sudo().search_count(
            [('device_id', '=', rec.id)]), 2)

    def test_one_bad_event_does_not_lose_the_rest(self):
        _dev, act, _rec = self.monitored_agent('m-15')
        bad = self.ev(2, 'app_usage', dict(APP, window_title='Q3 salaries.xlsx - Excel'))
        res = self.send(act, [self.ev(1, 'app_usage', APP), bad, self.ev(3, 'app_usage', APP)])
        self.assertEqual([r['status'] for r in res['results']], ['accepted', 'rejected', 'accepted'])
        self.assertEqual(res['results'][1]['reason'], 'unknown_field:window_title')

    def test_timestamps_are_validated(self):
        _dev, act, _rec = self.monitored_agent('m-16')
        res = self.send(act, [self.ev(1, 'session', {'kind': 'unlock'}, minutes_ago=-30),
                              self.ev(2, 'session', {'kind': 'unlock'}, minutes_ago=60 * 24 * 30),
                              self.ev(3, 'session', {'kind': 'unlock'}, minutes_ago=60 * 24 * 3)])
        self.assertEqual([r.get('reason') or r['status'] for r in res['results']],
                         ['future', 'too_old', 'accepted'])

    def test_excluded_domain_is_refused_even_if_an_agent_sends_it(self):
        _dev, act, rec = self.monitored_agent('m-17')
        self.company.sg_mon_domain_exclude = 'mybank.net'
        self.addCleanup(setattr, self.company, 'sg_mon_domain_exclude', False)
        res = self.send(act, [self.ev(1, 'domain', {'domain': 'www.mybank.net', 'browser': 'chrome'}),
                              self.ev(2, 'domain', {'domain': 'news.net', 'browser': 'chrome'})])
        self.assertEqual([r.get('reason') or r['status'] for r in res['results']], ['excluded', 'accepted'])

    def test_screenshot_status_events_are_refused_unless_screenshots_are_permitted(self):
        _dev, act, _rec = self.monitored_agent('m-18')
        res = self.send(act, [self.ev(1, 'screenshot', {'trigger': 'scheduled', 'result': 'captured'})])
        self.assertEqual(res['results'][0]['reason'], 'category_disabled')

    def test_batch_shape_errors(self):
        _dev, act, _rec = self.monitored_agent('m-19')
        for body in ({}, {'events': []}, {'events': 'x'}, {'events': [{}] * 201},
                     {'events': [{}], 'extra': 1}, {'events': [{}], 'batch_id': 'x'}):
            err = self.sg_error(lambda b=body: self.msvc.events(self.company, act, b, '203.0.113.9'))
            self.assertEqual(err.code, 'sg.request.invalid', body)

    def test_suspended_computer_stops_at_once(self):
        _dev, act, rec = self.monitored_agent('m-20')
        rec.with_user(self.dmanager)._transition('suspend', 'investigation')
        err = self.sg_error(lambda: self.send(act, [self.ev(1, 'app_usage', APP)]))
        self.assertEqual(err.code, 'sg.device.not_approved')

    def test_refusing_a_category_is_logged_once_an_hour(self):
        _dev, act, rec = self.monitored_agent('m-21', toggles={'mon_app_usage': True})
        for n in range(3):
            self.send(act, [self.ev(n + 1, 'usb', {'action': 'connected', 'vendor_id': '0781',
                                                  'product_id': '5581', 'device_class': 'storage'})])
        self.assertEqual(self.log_events(rec).count('events_refused'), 1)

    def test_rate_limit(self):
        _dev, act, _rec = self.monitored_agent('m-22')
        self.env['ir.config_parameter'].sudo().set_param('secure_guard_device.rl.events', '2/300')
        self.send(act, [self.ev(1, 'app_usage', APP)])
        self.send(act, [self.ev(2, 'app_usage', APP)])
        err = self.sg_error(lambda: self.send(act, [self.ev(3, 'app_usage', APP)]))
        self.assertEqual((err.code, err.status), ('sg.rate_limited', 429))

    # ------------------------------------------------------------------ retention
    def test_retention_deletes_only_old_rows_of_this_company(self):
        _dev, act, rec = self.monitored_agent('m-23')
        self.send(act, [self.ev(1, 'app_usage', APP, minutes_ago=5),
                        self.ev(2, 'app_usage', APP, minutes_ago=60 * 24 * 3)])
        self.company.sg_mon_retention_days = 1
        self.addCleanup(setattr, self.company, 'sg_mon_retention_days', 90)
        self.env['secure.guard.monitor.app.usage']._cron_purge()
        self.env.invalidate_all()
        left = self.env['secure.guard.monitor.app.usage'].sudo().search([('device_id', '=', rec.id)])
        self.assertEqual(left.mapped('event_uid'), ['evt0000000000001'])
