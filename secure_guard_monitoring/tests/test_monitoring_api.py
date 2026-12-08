# -*- coding: utf-8 -*-
"""The monitoring API over real HTTP."""
from odoo.tests.common import tagged

from odoo.addons.secure_guard_device.tests.test_device_api import TestDeviceApi as _Base

BASE = '/sg/api/v1'


@tagged('post_install', '-at_install')
class TestMonitoringApi(_Base):

    def approve(self, dev):
        rec = self.env['secure.guard.device'].sudo().search([('agent_install_id', '=', dev.install_id)])
        rec.with_user(self.owner).action_approve()
        return rec

    def ev(self, n, minutes_ago=5):
        from datetime import timedelta
        from odoo import fields
        at = (fields.Datetime.now().replace(microsecond=0) - timedelta(minutes=minutes_ago))
        return {'event_id': 'api%013d' % n, 'category': 'app_usage',
                'occurred_at': at.strftime('%Y-%m-%dT%H:%M:%SZ'),
                'data': {'process_name': 'chrome.exe', 'duration_seconds': 60}}

    def test_unauthenticated_calls_are_refused(self):
        for method, path in (('GET', '/devices/me/notice'), ('POST', '/devices/me/notice/ack'),
                             ('POST', '/devices/me/events')):
            res, p = self.call(method, path)
            self.assertEqual(res.status_code, 401, path)
            self.assertEqual(p['error']['code'], 'sg.device.auth_failed')

    def test_full_flow_notice_ack_events(self):
        dev, token = self.enrol('mon-api-pc')
        self.call('POST', '/devices/register', dev.activation_body(), bearer=token)
        res, p = self.call('POST', '/devices/me/events', {'events': [self.ev(1)]}, bearer=token)
        self.assertEqual((res.status_code, p['error']['code']), (403, 'sg.device.not_approved'))
        rec = self.approve(dev)
        notice = self.env['secure.guard.monitor.notice'].sudo().create({'company_id': self.company.id})
        notice.with_user(self.owner).action_publish()
        rec.with_user(self.owner).write({'mon_app_usage': True})
        res, p = self.call('GET', '/devices/me/notice', bearer=token)
        self.assertEqual((res.status_code, p['notice']['body']['notice_version']), (200, 1), p)
        res, p = self.call('POST', '/devices/me/events', {'events': [self.ev(2)]}, bearer=token)
        self.assertEqual(p['results'][0]['reason'], 'category_disabled')     # not acknowledged yet
        res, p = self.call('POST', '/devices/me/notice/ack', {'notice_version': 1, 'account': 'amina'},
                           bearer=token)
        self.assertEqual((res.status_code, p['acknowledged_version']), (200, 1), p)
        res, p = self.call('POST', '/devices/me/events', {'batch_id': 'api-batch-0000001',
                                                          'events': [self.ev(3), self.ev(3)]}, bearer=token)
        self.assertEqual(p['summary'], {'accepted': 1, 'duplicate': 1, 'rejected': 0}, p)

    def test_malformed_bodies_are_rejected_cleanly(self):
        dev, token = self.enrol('mon-api-pc-2')
        self.call('POST', '/devices/register', dev.activation_body(), bearer=token)
        self.approve(dev)
        for body in ({}, {'events': 5}, {'events': [1, 2]}):
            res, p = self.call('POST', '/devices/me/events', body, bearer=token)
            self.assertIn(res.status_code, (200, 400), body)
            if res.status_code == 400:
                self.assertEqual(p['error']['code'], 'sg.request.invalid')
