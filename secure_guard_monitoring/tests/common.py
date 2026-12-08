# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests.common import new_test_user

from odoo.addons.secure_guard_device.tests.common import DeviceCommon, MANAGER, OWNER, VIEWER  # noqa: F401

ACTIVITY_VIEWER = 'base.group_user,secure_guard_monitoring.group_monitor_viewer'
ALL_TOGGLES = {'mon_session': True, 'mon_app_usage': True, 'mon_domain': True,
               'mon_activity': True, 'mon_usb': True, 'mon_network': True, 'mon_alert': True}


class MonitorCommon(DeviceCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Notice = cls.env['secure.guard.monitor.notice']
        cls.msvc = cls.env['secure.guard.device.service']
        users = dict(company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.act_viewer = new_test_user(cls.env, login='mon_act_viewer', groups=ACTIVITY_VIEWER, **users)

    # ------------------------------------------------------------------ helpers
    def publish_notice(self, company=None, body='Test notice'):
        n = self.Notice.sudo().create({'company_id': (company or self.company).id, 'body': body})
        n.with_user(self.owner).action_publish()
        return n

    def monitored_agent(self, label=None, toggles=None, notice=True, ack=True):
        """An approved computer with a published notice, the given toggles on and (by default)
        the notice acknowledged -> (FakeDevice, activation, registry row)."""
        dev, act, rec = self.approved_agent(label)
        n = self.publish_notice() if notice else None
        rec.with_user(self.owner).write(dict(ALL_TOGGLES if toggles is None else toggles))
        if notice and ack:
            self.msvc.notice_ack(self.company, act, {'notice_version': n.version, 'account': 'ACME\\amina'},
                                 '203.0.113.9')
        return dev, act, rec

    @staticmethod
    def stamp(minutes_ago=5):
        return (fields.Datetime.now().replace(microsecond=0) - timedelta(minutes=minutes_ago)
                ).strftime('%Y-%m-%dT%H:%M:%SZ')

    def ev(self, n, category, data, minutes_ago=5):
        return {'event_id': 'evt%013d' % n, 'category': category,
                'occurred_at': self.stamp(minutes_ago), 'data': data}

    def send(self, act, events, batch_id=None):
        body = {'events': events}
        if batch_id:
            body['batch_id'] = batch_id
        return self.msvc.events(self.company, act, body, '203.0.113.9')
