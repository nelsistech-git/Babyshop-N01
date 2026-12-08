# -*- coding: utf-8 -*-
"""Licence REST API, mounted at /sg/api/v1 (see docs/03-api-specification.md).

This controller only does transport work: HTTPS enforcement, size limits, JSON parsing,
tenant resolution, the error envelope and security headers. Business rules live in
``secure.guard.license.service``.

Database selection: the routes use ``auth='public'``, so Odoo must be able to pick the
database without a session. Run with ``db_name = <db>`` (or a ``dbfilter`` matching one
database) in odoo.conf. See doc/INSTALL.md.
"""
import json
import logging
import uuid

from odoo import http
from odoo.http import Response, request

from ..models.crypto import KeyConfigError
from ..models.errors import SGError, auth_failed, invalid_license

_logger = logging.getLogger(__name__)

BASE = '/sg/api/v1'
MAX_BODY = 16 * 1024
# Routes that legitimately carry more (path -> bytes). Other addons register theirs here at import
# time; every other route keeps the 16 KB limit. The limit is checked BEFORE the body is read.
MAX_BODY_OVERRIDES = {}
SECURITY_HEADERS = [
    ('Cache-Control', 'no-store'),
    ('Pragma', 'no-cache'),
    ('X-Content-Type-Options', 'nosniff'),
    ('Strict-Transport-Security', 'max-age=31536000; includeSubDomains'),
    ('Referrer-Policy', 'no-referrer'),
]


def _unknown_tenant():
    return SGError('sg.tenant.unknown', 'Unknown tenant.', 404)


class Ctx:
    """Everything a handler needs, resolved and validated by the transport layer."""

    def __init__(self, svc, company, body, ip, headers):
        self.svc, self.company, self.body, self.ip, self.headers = svc, company, body, ip, headers

    @property
    def bearer(self):
        return self.headers.get('Authorization', '')

    @property
    def serial(self):
        return self.headers.get('X-SG-License', '')


class SecureGuardLicenseController(http.Controller):

    # ------------------------------------------------------------------ transport
    def _read_body(self, method):
        if method != 'POST':
            return {}
        req = request.httprequest
        length = req.content_length
        if length is None:
            raise SGError('sg.request.invalid', 'Content-Length is required.', 411)
        if length > MAX_BODY_OVERRIDES.get(req.path, MAX_BODY):   # rejected before a single byte is read
            raise SGError('sg.request.too_large', 'The request is too large.', 413)
        raw = req.get_data(cache=False)
        if not raw.strip():
            return {}
        if not (req.mimetype or '').startswith('application/json'):
            raise SGError('sg.request.invalid', 'Content-Type must be application/json.', 415)
        try:
            body = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise SGError('sg.request.invalid', 'The request body is not valid JSON.', 400) from None
        if not isinstance(body, dict):
            raise SGError('sg.request.invalid', 'The request body must be a JSON object.', 400)
        return body

    def _run(self, handler, unknown_tenant=_unknown_tenant, needs_tenant=True):
        request_id = uuid.uuid4().hex[:16]
        status, payload, extra = 200, None, []
        try:
            env = request.env(su=True)
            env = env(context=dict(env.context, tracking_disable=True))
            icp = env['ir.config_parameter'].sudo()
            req = request.httprequest
            if req.scheme != 'https' and icp.get_param(
                    'secure_guard_license.allow_insecure_http') != '1':
                raise SGError('sg.transport.https_required', 'HTTPS is required.', 400)
            body = self._read_body(req.method)
            svc = env['secure.guard.license.service']
            company = None
            if needs_tenant:
                company = svc.resolve_company((req.headers.get('X-SG-Tenant') or '').strip())
                if not company:
                    raise unknown_tenant()
            payload = handler(Ctx(svc, company, body, req.remote_addr or '', req.headers))
            if isinstance(payload, tuple):      # (payload, http_status), e.g. 202 Accepted
                payload, status = payload
        except SGError as exc:
            status = exc.status
            payload = {'error': {'code': exc.code, 'message': exc.message,
                                 'request_id': request_id}}
            if exc.details:
                payload['error']['details'] = exc.details
            if exc.retry_after:
                payload['error']['retry_after_seconds'] = exc.retry_after
                extra.append(('Retry-After', str(exc.retry_after)))
        except KeyConfigError:
            _logger.error('Secure Guard licence API: server secrets are not configured '
                          '(request %s)', request_id)
            request.env.cr.rollback()
            status, payload = 503, {'error': {
                'code': 'sg.server.misconfigured', 'request_id': request_id,
                'message': 'The server is not configured for licensing.'}}
        except Exception:  # noqa: BLE001 - never leak internals to the client
            _logger.exception('Secure Guard licence API: unexpected error (request %s)',
                              request_id)
            request.env.cr.rollback()
            status, payload = 500, {'error': {
                'code': 'sg.server.error', 'request_id': request_id,
                'message': 'The server could not complete the request.'}}
        headers = SECURITY_HEADERS + [('X-Request-Id', request_id)] + extra
        if isinstance(payload, Response):      # a handler may return a raw response (file download)
            for key, value in headers:
                payload.headers[key] = value
            return payload
        return request.make_json_response(payload, status=status, headers=headers)

    _route = dict(type='http', auth='public', csrf=False, save_session=False)

    # ------------------------------------------------------------------ meta
    @http.route(BASE + '/health', methods=['GET'], **_route)
    def health(self, **_kw):
        return self._run(lambda c: {'status': 'ok'}, needs_tenant=False)

    @http.route(BASE + '/meta/server', methods=['GET'], **_route)
    def meta_server(self, **_kw):
        return self._run(lambda c: c.svc.meta(c.company))

    # ------------------------------------------------------------------ licence (serial)
    @http.route(BASE + '/license/validate', methods=['POST'], **_route)
    def license_validate(self, **_kw):
        return self._run(lambda c: c.svc.validate_serial(c.company, c.serial, c.body, c.ip),
                         unknown_tenant=invalid_license)

    @http.route(BASE + '/license/activate', methods=['POST'], **_route)
    def license_activate(self, **_kw):
        return self._run(lambda c: c.svc.activate(c.company, c.serial, c.body, c.ip),
                         unknown_tenant=invalid_license)

    # ------------------------------------------------------------------ device authentication
    @http.route(BASE + '/devices/auth/challenge', methods=['POST'], **_route)
    def device_challenge(self, **_kw):
        return self._run(lambda c: c.svc.auth_challenge(c.company, c.body.get('device_id'), c.ip),
                         unknown_tenant=auth_failed)

    @http.route(BASE + '/devices/auth/token', methods=['POST'], **_route)
    def device_token(self, **_kw):
        return self._run(lambda c: c.svc.auth_token(c.company, c.body, c.ip),
                         unknown_tenant=auth_failed)

    # ------------------------------------------------------------------ licence (device token)
    @http.route(BASE + '/license/lease', methods=['GET'], **_route)
    def license_lease(self, **_kw):
        def handler(c):
            act = c.svc.authenticate(c.company, c.bearer, allow_revoked=True)
            return c.svc.lease(act, c.ip)
        return self._run(handler, unknown_tenant=auth_failed)

    @http.route(BASE + '/license/status', methods=['GET'], **_route)
    def license_status(self, **_kw):
        def handler(c):
            act = c.svc.authenticate(c.company, c.bearer, allow_revoked=True)
            return c.svc.status(act, c.headers.get('X-SG-Fingerprint'), c.ip)
        return self._run(handler, unknown_tenant=auth_failed)

    @http.route(BASE + '/license/devices/register', methods=['POST'], **_route)
    def license_device_register(self, **_kw):
        def handler(c):
            act = c.svc.authenticate(c.company, c.bearer)
            return c.svc.register_device(act, c.body, c.ip)
        return self._run(handler, unknown_tenant=auth_failed)

    @http.route(BASE + '/license/renewal/verify', methods=['POST'], **_route)
    def license_renewal_verify(self, **_kw):
        def handler(c):
            act = c.svc.authenticate(c.company, c.bearer)
            return c.svc.renewal_verify(act, c.body, c.ip)
        return self._run(handler, unknown_tenant=auth_failed)

    @http.route(BASE + '/license/deactivate', methods=['POST'], **_route)
    def license_deactivate(self, **_kw):
        def handler(c):
            act = c.svc.authenticate(c.company, c.bearer, allow_revoked=True)
            return c.svc.deactivate(act, c.ip)
        return self._run(handler, unknown_tenant=auth_failed)

    # ------------------------------------------------------------------ administration
    @http.route(BASE + '/license/revoke', methods=['POST'], **_route)
    def license_revoke(self, **_kw):
        def handler(c):
            auth = c.bearer
            key = auth[7:].strip() if auth.startswith('Bearer ') else ''
            return c.svc.admin_revoke(c.company, key, c.body, c.ip)
        return self._run(handler)
