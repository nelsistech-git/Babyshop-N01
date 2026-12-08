# -*- coding: utf-8 -*-
import base64
from datetime import timedelta

from odoo import fields
from odoo.tests.common import new_test_user

from odoo.addons.secure_guard_license.tests.common import (  # noqa: F401
    ENV_KEYS, MANAGER_GROUPS, VIEWER_GROUPS, FakeDevice, SGCommon)

OWNER = 'base.group_user,secure_guard_device.group_device_owner'
MANAGER = 'base.group_user,secure_guard_device.group_device_manager'
VIEWER = 'base.group_user,secure_guard_device.group_device_viewer'
MSI = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'installer-bytes'
PKG = b'xar!' + b'installer-bytes'


class DeviceCommon(SGCommon):
    """A licensed company, three kinds of staff, an office, an employee and a helper that brings a
    fake agent installation through activation and registration."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dsvc = cls.env['secure.guard.device.service']
        cls.Device = cls.env['secure.guard.device']
        users = dict(company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.owner = new_test_user(cls.env, login='dev_owner', groups=OWNER, **users)
        cls.dmanager = new_test_user(cls.env, login='dev_manager', groups=MANAGER, **users)
        cls.dviewer = new_test_user(cls.env, login='dev_viewer', groups=VIEWER, **users)
        cls.owner2 = new_test_user(
            cls.env, login='dev_owner2', groups=OWNER, company_id=cls.company2.id,
            company_ids=[(6, 0, cls.company2.ids)])
        cls.office = cls.env['secure.guard.office'].create({
            'name': 'Dhaka HQ', 'company_id': cls.company.id,
            'public_ip_ranges': '203.0.113.0/24'})
        cls.employee = cls.env['hr.employee'].create({'name': 'Amina Rahman',
                                                      'company_id': cls.company.id})
        cls.lic, cls.serial = cls.make_license_cls()

    @classmethod
    def make_license_cls(cls):
        lic, serial = cls.License.generate([{
            'company_id': cls.company.id, 'plan_id': cls.plan_annual.id}])[0]
        lic.action_activate()
        return lic, serial

    # ------------------------------------------------------------------ helpers
    def agent(self, label=None, register=True, ip='203.0.113.9', **over):
        """-> (FakeDevice, activation, register response or None)."""
        dev = FakeDevice(label, product='agent')
        _d, _res = self.activate(self.serial, dev, ip=ip)
        act = self.env['secure.guard.license.activation'].sudo().search(
            [('install_id', '=', dev.install_id)])
        res = None
        if register:
            res = self.dsvc.register(self.company, act, dev.activation_body(
                os_version='10.0.22631', **over), ip)
        return dev, act, res

    def device_for(self, act):
        return self.Device.sudo().search([('license_device_id', '=', act.device_id.id)])

    def approved_agent(self, label=None):
        dev, act, _res = self.agent(label)
        rec = self.device_for(act)
        rec.sudo().write({'office_id': self.office.id})
        rec.sudo().write({'employee_id': self.employee.id})        # through the registry: the assignment is logged
        rec.with_user(self.owner).action_approve()
        return dev, act, rec

    def token(self, dev):
        ch = self.svc.auth_challenge(self.company, dev.install_id, '192.0.2.1')
        return self.svc.auth_token(self.company, {
            'device_id': dev.install_id, 'nonce': ch['nonce'],
            'signature': dev.sign(ch['nonce'])}, '192.0.2.1')['access_token']

    def health_body(self, when=None, **over):
        when = when or fields.Datetime.now().replace(microsecond=0) - timedelta(seconds=30)
        body = {'collected_at': when.strftime('%Y-%m-%dT%H:%M:%SZ'), 'uptime_seconds': 7200,
                'disk_free_percent': 44.5, 'memory_used_percent': 61.0, 'cpu_load_percent': 9.0,
                'pending_reboot': False, 'os_version': 'Windows 11 23H2', 'agent_version': '1.0.0'}
        body.update(over)
        return body

    def log_events(self, rec):
        return self.env['secure.guard.device.log'].sudo().search(
            [('device_id', '=', rec.id)], order='id').mapped('event')
