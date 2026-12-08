# -*- coding: utf-8 -*-
"""GET /sg/api/v1/server/identity?nonce=... - signed proof of which deployment answers.

Transport only. The licence controller's runner is reused as a helper object (HTTPS enforcement,
size limits, tenant resolution, error envelope, security headers) so this endpoint behaves exactly
like every other Secure Guard route."""
from odoo import http
from odoo.http import request

from odoo.addons.secure_guard_license.controllers.main import BASE, SecureGuardLicenseController

_runner = SecureGuardLicenseController()


class SecureGuardMultisiteController(http.Controller):

    @http.route(BASE + '/server/identity', methods=['GET'], type='http', auth='public',
                csrf=False, save_session=False)
    def server_identity(self, **_kw):
        nonce = request.httprequest.args.get('nonce', '')
        return _runner._run(lambda c: c.svc.env['secure.guard.multisite.service'].identity(
            c.company, nonce, c.ip))
