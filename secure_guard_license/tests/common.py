# -*- coding: utf-8 -*-
import hashlib
import os
import uuid
from unittest.mock import patch

from odoo.tests.common import TransactionCase, new_test_user

from ..models import crypto
from ..models.errors import SGError

ENV_KEYS = {
    'SG_LICENSE_HMAC_KEY': 'unit-test-hmac-key-0123456789-abcdef',
    'SG_FIELD_ENCRYPTION_KEY': 'unit-test-enc-key-0123456789-abcdef',
}
MANAGER_GROUPS = 'base.group_user,secure_guard_license.group_license_manager,hr.group_hr_user'
VIEWER_GROUPS = 'base.group_user,secure_guard_license.group_license_viewer'


class FakeDevice:
    """Stands in for an installed Browser/Agent: owns an Ed25519 key and a fingerprint."""

    def __init__(self, label=None, product='browser'):
        self.priv_der, self.public_b64 = crypto.generate_keypair()
        self.fingerprint = hashlib.sha256((label or uuid.uuid4().hex).encode()).hexdigest()
        self.product = product
        self.name = 'PC-%s' % (label or uuid.uuid4().hex[:6])
        self.install_id = None
        self.lease_pub = None

    def activation_body(self, **over):
        body = {'product': self.product, 'fingerprint': self.fingerprint,
                'public_key': self.public_b64, 'device_name': self.name, 'os': 'Windows 11',
                'app_version': '1.0.0'}
        body.update(over)
        return body

    def sign(self, nonce):
        import base64
        return base64.b64encode(crypto.sign_bytes(self.priv_der, nonce.encode())).decode()


class SGCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        patcher = patch.dict(os.environ, ENV_KEYS)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        # The service writes some rows through a second cursor (so denials and throttle hits
        # survive a rolled-back request). In test mode that cursor shares the test transaction.
        cls.registry.enter_test_mode(cls.cr)
        cls.addClassCleanup(cls.registry.leave_test_mode)
        cls.env.cr.execute('DELETE FROM secure_guard_license_throttle')
        cls.company = cls.env.company
        cls.company.sg_tenant_slug = 'acme-test'
        cls.company2 = cls.env['res.company'].create({'name': 'Other Co', 'sg_tenant_slug': 'other-co'})
        cls.manager = new_test_user(cls.env, login='sg_manager', groups=MANAGER_GROUPS,
                                    company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.viewer = new_test_user(cls.env, login='sg_viewer', groups=VIEWER_GROUPS,
                                   company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.outsider = new_test_user(cls.env, login='sg_outsider', groups='base.group_user',
                                     company_id=cls.company.id,
                                     company_ids=[(6, 0, cls.company.ids)])
        cls.manager2 = new_test_user(cls.env, login='sg_manager2', groups=MANAGER_GROUPS,
                                     company_id=cls.company2.id,
                                     company_ids=[(6, 0, cls.company2.ids)])
        cls.License = cls.env['secure.guard.license']
        cls.svc = cls.env['secure.guard.license.service']
        cls.plan_annual = cls.env.ref('secure_guard_license.plan_annual')
        cls.plan_trial = cls.env.ref('secure_guard_license.plan_trial')

    # -- helpers
    def make_license(self, company=None, plan=None, start=False, **vals):
        vals = dict(vals, company_id=(company or self.company).id,
                    plan_id=(plan or self.plan_annual).id)
        lic, serial = self.License.generate([vals])[0]
        if start:
            lic.action_activate()
        return lic, serial

    def activate(self, serial, device=None, company=None, ip='192.0.2.1', **over):
        device = device or FakeDevice()
        res = self.svc.activate(company or self.company, serial, device.activation_body(**over), ip)
        device.install_id = res['device_id']
        return device, res

    def events(self, lic):
        """Fresh read of a licence's log (some entries are written through a second cursor)."""
        return self.env['secure.guard.license.log'].sudo().search(
            [('license_id', '=', lic.id)], order='id').mapped('event')

    def sg_error(self, fn, *args, **kwargs):
        """Call ``fn`` and return the SGError it raises.

        Deliberately not ``assertRaises``: Odoo's version rolls back a savepoint, which would
        also undo the rows the service writes through its second cursor (denial log entries and
        rate-limit counters) - in production those are separate, committed transactions.
        """
        try:
            fn(*args, **kwargs)
        except SGError as exc:
            return exc
        self.fail('SGError not raised')
