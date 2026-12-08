# -*- coding: utf-8 -*-
"""Business logic behind GET /sg/api/v1/server/identity (controllers only transport)."""
import logging

from odoo import SUPERUSER_ID, api, fields, models

from odoo.addons.secure_guard_license.models import crypto
from odoo.addons.secure_guard_license.models.errors import SGError, bad_request

from . import multisite_logic as logic
from odoo.addons.secure_guard_license.models.rpc_guard import service_only

_logger = logging.getLogger(__name__)
IDENTITY_LIMIT = (60, 300)     # per source address and tenant: 60 requests / 5 minutes


@service_only
class SecureGuardMultisiteService(models.AbstractModel):
    _name = 'secure.guard.multisite.service'
    _description = 'Secure Guard Multi-site Service'

    def _limit(self):
        raw = self.env['ir.config_parameter'].sudo().get_param('secure_guard_multisite.rl.identity')
        try:
            limit, window = (int(x) for x in raw.split('/'))
            return limit, window
        except (AttributeError, ValueError):
            return IDENTITY_LIMIT

    def _rate(self, ip, tenant):
        limit, window = self._limit()
        Throttle = self.env['secure.guard.license.throttle']
        key = Throttle._key('ms-identity', '%s|%s' % (tenant, ip or '-'))
        count, retry = Throttle.sudo()._peek(key, window)
        if count >= limit:
            raise SGError('sg.rate_limited', 'Too many requests. Please wait.', 429, retry_after=retry)
        with self.pool.cursor() as cr:        # counted even if this request is rolled back
            api.Environment(cr, SUPERUSER_ID, {})['secure.guard.license.throttle']._hit(key, window)

    def identity(self, company, nonce, ip):
        """Signed proof that this server is the deployment of ``company``.

        Public (no credentials): it reveals only the tenant id the caller already had to send,
        the deployment id and the addresses the owner authorised. The signature uses the tenant
        key that installed software pinned when it was activated; the caller's own random nonce
        is echoed inside the signed body, so an old answer cannot be replayed.
        """
        if not logic.valid_nonce(nonce):
            raise bad_request('Query parameter "nonce" must be 16-64 URL-safe characters.')
        self._rate(ip, company.sg_tenant_slug)
        dep = self.env['secure.guard.deployment'].sudo().search(
            [('company_id', '=', company.id)], limit=1)
        company = company.sudo()
        if not dep or not company.sg_signing_key_id:
            raise SGError('sg.server.not_ready',
                          'This server is not ready for installations yet.', 503)
        issued = fields.Datetime.now().replace(microsecond=0).strftime('%Y-%m-%dT%H:%M:%SZ')
        body = dep.identity_body(nonce, issued)
        return crypto.sign_lease(company._sg_signing_private_der(), company.sg_signing_key_id, body)
