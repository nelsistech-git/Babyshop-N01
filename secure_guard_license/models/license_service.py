# -*- coding: utf-8 -*-
"""Business logic behind the licence REST API.

The HTTP layer (controllers/main.py) only parses requests and renders errors; every rule
lives here so it can be tested without HTTP.

Tenant isolation: every method receives the tenant's ``company`` (resolved from the
credential, never from the request body) and every search carries that company in its
domain. ``sudo()`` is used only after the company is fixed.
"""
import hmac
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta

from odoo import SUPERUSER_ID, api, fields, models

from . import crypto
from .errors import SGError, auth_failed, bad_request, invalid_license
from .license import MANAGER_GROUP, utc_today
from .rpc_guard import service_only

_logger = logging.getLogger(__name__)

TOKEN_TTL = 900            # seconds; matches docs/03-api-specification.md
NONCE_TTL = 60
PRODUCTS = ('browser', 'agent')
ISO_RE = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
VERSION_RE = re.compile(r'^[0-9A-Za-z.+_-]{1,32}$')

# name -> (max failures, window seconds). Overridable with ir.config_parameter
# ``secure_guard_license.rl.<name>`` = "<limit>/<window>".
RATE_LIMITS = {
    'activate_fail_ip': (10, 600),
    'validate_fail_ip': (20, 600),
    'token_ip': (300, 300),
    'token_device': (30, 300),
    'admin_fail_ip': (10, 600),
}
DENIAL_CODES = {
    'sg.license.suspended', 'sg.license.revoked', 'sg.license.expired', 'sg.license.limit_reached',
}


def iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


@service_only
class SecureGuardLicenseService(models.AbstractModel):
    _name = 'secure.guard.license.service'
    _description = 'Secure Guard Licence Service'

    # ================================================================== plumbing
    def _hmac_key(self):
        return crypto.derive_key(crypto.load_secret('SG_LICENSE_HMAC_KEY'), 'license-hmac')

    @api.model
    def resolve_company(self, slug):
        if not isinstance(slug, str) or not 3 <= len(slug) <= 64:
            return self.env['res.company']
        return self.env['res.company'].sudo().search([('sg_tenant_slug', '=', slug)], limit=1)

    def _limit(self, name):
        raw = self.env['ir.config_parameter'].sudo().get_param('secure_guard_license.rl.' + name)
        try:
            limit, window = (int(x) for x in raw.split('/'))
            return limit, window
        except (AttributeError, ValueError):
            return RATE_LIMITS[name]

    def _rl_check(self, name, ident):
        limit, window = self._limit(name)
        count, retry = self.env['secure.guard.license.throttle'].sudo()._peek(
            self.env['secure.guard.license.throttle']._key(name, ident), window)
        if count >= limit:
            raise SGError('sg.rate_limited', 'Too many attempts. Please wait.', 429,
                          retry_after=retry)

    def _rl_hit(self, name, ident):
        """Persist a hit in its own transaction so it survives the request's rollback."""
        _limit, window = self._limit(name)
        with self.pool.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env['secure.guard.license.throttle']._hit(
                env['secure.guard.license.throttle']._key(name, ident), window)

    def _autonomous_log(self, license_id, event, ip=None, note=None, activation_id=None,
                        device_id=None, actor_type='device'):
        """Write a log entry in its own transaction (denials must be recorded even though
        the request itself is rejected)."""
        with self.pool.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            license_ = env['secure.guard.license'].browse(license_id)
            env['secure.guard.license.log'].record(
                license_, event, actor_type=actor_type, ip=ip, note=note,
                activation=env['secure.guard.license.activation'].browse(activation_id),
                device=env['secure.guard.license.device'].browse(device_id))

    def _find_license(self, company, serial_raw):
        """Locate by keyed hash inside the tenant. Same error for every miss."""
        serial = crypto.normalize_serial(serial_raw)
        if not serial:
            raise invalid_license()
        digest = crypto.hash_serial(self._hmac_key(), serial)
        lic = self.env['secure.guard.license'].sudo().with_context(active_test=False).search(
            [('company_id', '=', company.id), ('serial_hash', '=', digest)], limit=1)
        if not lic:
            raise invalid_license()
        return lic

    @staticmethod
    def _text(body, key, maxlen, required=True, regex=None):
        value = body.get(key)
        if value is None and not required:
            return None
        if not isinstance(value, str):
            raise bad_request('Field "%s" is required.' % key)
        value = value.strip()
        if (required and not value) or len(value) > maxlen or any(
                ord(c) < 32 for c in value) or (regex and not regex.match(value)):
            raise bad_request('Field "%s" is not valid.' % key)
        return value

    @staticmethod
    def _license_state_error(lic):
        if lic.state == 'revoked':
            return SGError('sg.license.revoked', 'This licence has been revoked.', 403)
        if lic.state == 'suspended':
            return SGError('sg.license.suspended', 'This licence is suspended.', 403)
        if lic.state == 'expired':
            return SGError('sg.license.expired', 'This licence has expired.', 403)
        return None

    # ================================================================== lease
    def _issue_lease(self, activation):
        lic = activation.license_id
        company = lic.company_id.sudo()
        company._sg_ensure_signing_key()
        self.env.cr.execute(
            'UPDATE secure_guard_license_activation SET lease_version = lease_version + 1 '
            'WHERE id = %s RETURNING lease_version', [activation.id])
        version = self.env.cr.fetchone()[0]
        activation.invalidate_recordset(['lease_version'])
        body = {
            'tenant': company.sg_tenant_slug,
            'device_id': activation.install_id,
            'product': activation.product,
            'license_type': lic.license_type,
            'issued_at': iso(datetime.utcnow()),
            'valid_until': iso(lic._valid_until()),
            'grace_until': iso(lic._grace_until()),
            'version': version,
        }
        return crypto.sign_lease(company._sg_signing_private_der(), company.sg_signing_key_id, body)

    # ================================================================== meta
    @api.model
    def meta(self, company):
        out = {'api_versions': ['v1'], 'tenant_slug': company.sg_tenant_slug,
               'policy_key_id': company.sg_signing_key_id or None}
        minimum = self.env['ir.config_parameter'].sudo().get_param(
            'secure_guard_license.min_client_browser')
        if minimum:
            out['min_client_versions'] = {'browser': minimum}
        return out

    # ================================================================== validate (pre-activation)
    def validate_serial(self, company, serial_raw, body, ip):
        self._rl_check('validate_fail_ip', ip)
        try:
            product = self._text(body, 'product', 16, required=False)
            if product is not None and product not in PRODUCTS:
                raise bad_request('Unknown product.')
            fingerprint = self._text(body, 'fingerprint', 64, required=False,
                                     regex=crypto.FINGERPRINT_RE)
            lic = self._find_license(company, serial_raw)
        except SGError:
            self._rl_hit('validate_fail_ip', ip)
            raise
        lic._sync_expiry()
        used = self._usage(lic)
        already = None
        if fingerprint:
            fp_hash = crypto.hash_fingerprint(self._hmac_key(), fingerprint)
            dev = lic.device_ids.filtered(lambda d: d.sudo().fingerprint_hash == fp_hash)
            already = bool(dev.activation_ids.filtered(
                lambda a: a.state == 'active' and (not product or a.product == product)))
        return {
            'valid': lic.state in ('draft', 'active'),
            'state': lic.state,
            'license_type': lic.license_type,
            'duration_days': lic.duration_days,
            'expires_on': lic.expires_on and str(lic.expires_on) or None,
            'available': {
                'devices': max(0, lic.max_devices - used['devices']),
                'browser': max(0, lic.max_browser - used['browser']),
                'agent': max(0, lic.max_agent - used['agent']),
            },
            'already_activated': already,
        }

    @staticmethod
    def _usage(lic):
        active = lic.activation_ids.filtered(lambda a: a.state == 'active')
        return {'devices': len(active.device_id),
                'browser': len(active.filtered(lambda a: a.product == 'browser')),
                'agent': len(active.filtered(lambda a: a.product == 'agent'))}

    # ================================================================== activate
    def activate(self, company, serial_raw, body, ip):
        self._rl_check('activate_fail_ip', ip)
        lic = None
        try:
            product = self._text(body, 'product', 16)
            if product not in PRODUCTS:
                raise bad_request('Unknown product.')
            fingerprint = self._text(body, 'fingerprint', 64, regex=crypto.FINGERPRINT_RE)
            public_key = self._text(body, 'public_key', 200)
            if crypto.parse_public_key(public_key) is None:
                raise bad_request('Field "public_key" must be a base64 Ed25519 SPKI key.')
            name = self._text(body, 'device_name', 128)
            os_name = self._text(body, 'os', 64, required=False) or ''
            os_version = self._text(body, 'os_version', 64, required=False) or ''
            app_version = self._text(body, 'app_version', 32, required=False, regex=VERSION_RE)
            lic = self._find_license(company, serial_raw)
            try:
                with self.env.cr.savepoint():
                    return self._activate_locked(
                        company, lic, product, fingerprint, public_key, name, os_name,
                        os_version, app_version, ip)
            except SGError:
                self.env.invalidate_all()
                raise
        except SGError as exc:
            if exc.code != 'sg.rate_limited':
                self._rl_hit('activate_fail_ip', ip)
            if lic and exc.code in DENIAL_CODES:
                self._autonomous_log(
                    lic.id, 'limit_reached' if exc.code == 'sg.license.limit_reached'
                    else 'activation_denied', ip=ip, note=exc.code)
            raise

    def _activate_locked(self, company, lic, product, fingerprint, public_key, name, os_name,
                         os_version, app_version, ip):
        env = self.env
        company._sg_ensure_signing_key()      # first activation of a tenant creates its key pair
        env.cr.execute('SELECT id FROM secure_guard_license WHERE id = %s FOR UPDATE', [lic.id])
        lic.invalidate_recordset()
        lic = lic.with_context(tracking_disable=True)
        lic._sync_expiry()
        err = self._license_state_error(lic)
        if err:
            raise err

        now = fields.Datetime.now()
        fp_hash = crypto.hash_fingerprint(self._hmac_key(), fingerprint)
        Device = env['secure.guard.license.device'].sudo().with_context(tracking_disable=True)
        device = Device.search([('license_id', '=', lic.id), ('fingerprint_hash', '=', fp_hash)],
                               limit=1)
        old = device.activation_ids.filtered(lambda a: a.state == 'active' and a.product == product)

        # ---- limits (re-installing the same product on the same device frees its own seat)
        active = lic.activation_ids.filtered(lambda a: a.state == 'active') - old
        if device.id not in active.device_id.ids and len(active.device_id) >= lic.max_devices:
            raise SGError('sg.license.limit_reached',
                          'This licence has no free installations left.', 409,
                          details={'limit': 'devices'})
        in_use = len(active.filtered(lambda a: a.product == product))
        if in_use >= (lic.max_browser if product == 'browser' else lic.max_agent):
            raise SGError('sg.license.limit_reached',
                          'This licence has no free installations left.', 409,
                          details={'limit': product})

        # ---- apply
        if not device:
            device = Device.create({
                'name': name, 'license_id': lic.id, 'fingerprint_hash': fp_hash,
                'os': os_name, 'os_version': os_version, 'first_seen': now,
            })
        reinstall = bool(old)
        if old:
            old._end('deactivated', 'Re-installed on the same device', actor_type='device', ip=ip)
            # The partial unique index allows one active row per device+product: the UPDATE
            # closing the old row must reach the database before the new row is INSERTed.
            old.flush_recordset()
        activation = env['secure.guard.license.activation'].sudo().with_context(
            tracking_disable=True).create({
                'install_id': uuid.uuid4().hex, 'license_id': lic.id, 'device_id': device.id,
                'product': product, 'state': 'active', 'public_key': public_key,
                'app_version': app_version or False, 'activated_at': now,
                'last_validated_at': now, 'public_ip': ip,
            })
        device.write({'name': name, 'os': os_name, 'os_version': os_version, 'last_seen': now,
                      'last_public_ip': ip})
        if lic.state == 'draft':
            lic._start_term()
            lic._log('activated', actor_type='device', ip=ip, activation=activation,
                     device=device, note='Term started by first activation: %s to %s' % (
                         lic.starts_on, lic.expires_on))
        lic._log('device_reactivated' if reinstall else 'device_activated', actor_type='device',
                 ip=ip, activation=activation, device=device,
                 note='%s on %s' % (product, name))
        lease = self._issue_lease(activation)
        return {
            'device_id': activation.install_id,
            'tenant_slug': company.sg_tenant_slug,
            'tenant_public_key': company.sg_signing_public_key,
            'lease': lease,
        }

    # ================================================================== device auth
    def auth_challenge(self, company, device_id, ip):
        self._rl_hit('token_ip', ip)
        self._rl_check('token_ip', ip)
        if not isinstance(device_id, str) or not crypto.INSTALL_ID_RE.match(device_id):
            raise bad_request('Field "device_id" is not valid.')
        self._rl_hit('token_device', device_id)
        self._rl_check('token_device', device_id)
        nonce = crypto.new_nonce()
        act = self.env['secure.guard.license.activation'].sudo().search(
            [('install_id', '=', device_id), ('company_id', '=', company.id),
             ('state', 'in', ('active', 'revoked'))], limit=1)
        if act:
            self.env.cr.execute(
                'UPDATE secure_guard_license_activation SET auth_nonce_hash = %s, '
                'auth_nonce_expires = %s WHERE id = %s',
                [crypto.sha256_hex(nonce), fields.Datetime.now() + timedelta(seconds=NONCE_TTL),
                 act.id])
        # Unknown devices get a nonce too: the endpoint must not reveal which IDs exist.
        return {'nonce': nonce, 'expires_in': NONCE_TTL}

    def auth_token(self, company, body, ip):
        self._rl_hit('token_ip', ip)
        self._rl_check('token_ip', ip)
        device_id = self._text(body, 'device_id', 32, regex=crypto.INSTALL_ID_RE)
        nonce = self._text(body, 'nonce', 128)
        signature = self._text(body, 'signature', 200)
        self._rl_hit('token_device', device_id)
        self._rl_check('token_device', device_id)
        act = self.env['secure.guard.license.activation'].sudo().search(
            [('install_id', '=', device_id), ('company_id', '=', company.id),
             ('state', 'in', ('active', 'revoked'))], limit=1)
        if not act:
            raise auth_failed()
        # Consume the nonce atomically: one challenge, one attempt.
        self.env.cr.execute(
            'UPDATE secure_guard_license_activation SET auth_nonce_hash = NULL, '
            'auth_nonce_expires = NULL WHERE id = %s AND auth_nonce_hash = %s '
            'AND auth_nonce_expires > %s RETURNING id',
            [act.id, crypto.sha256_hex(nonce), fields.Datetime.now()])
        if not self.env.cr.fetchone():
            raise auth_failed()
        if not crypto.verify_bytes(act.sudo().public_key, nonce.encode('utf-8'), signature):
            raise auth_failed()
        now = int(time.time())
        token = crypto.make_token(company._sg_signing_private_der(), {
            'typ': 'device', 'tnt': company.sg_tenant_slug, 'did': act.install_id,
            'iat': now, 'exp': now + TOKEN_TTL, 'jti': uuid.uuid4().hex,
        })
        return {'access_token': token, 'token_type': 'Bearer', 'expires_in': TOKEN_TTL}

    def authenticate(self, company, authorization, allow_revoked=False):
        """Bearer device token -> activation. ``allow_revoked`` lets a device whose licence
        was revoked still read its own status (that is how it learns it was revoked)."""
        if not authorization or not authorization.startswith('Bearer '):
            raise auth_failed()
        token = authorization[7:].strip()
        try:
            unverified = json.loads(crypto._b64u_dec(token.split('.')[1]))
        except Exception:  # noqa: BLE001
            raise auth_failed() from None
        if isinstance(unverified, dict) and unverified.get('tnt') not in (
                None, company.sg_tenant_slug):
            raise SGError('sg.tenant.mismatch', 'The credential belongs to another tenant.', 403)
        if not company.sg_signing_public_key:
            raise auth_failed()
        payload = crypto.parse_token(token, company.sg_signing_public_key, int(time.time()))
        if not payload or payload.get('tnt') != company.sg_tenant_slug:
            raise auth_failed()
        act = self.env['secure.guard.license.activation'].sudo().search(
            [('install_id', '=', payload.get('did')), ('company_id', '=', company.id)], limit=1)
        if not act or not (act.state == 'active' or (allow_revoked and act.state == 'revoked')):
            raise auth_failed()
        return act

    # ================================================================== lease / status
    def lease(self, activation, ip):
        lic = activation.license_id
        lic._sync_expiry()
        err = self._license_state_error(lic)
        if err:
            raise err
        if activation.state == 'revoked':
            raise SGError('sg.license.revoked', 'This installation has been revoked.', 403)
        activation.sudo().write({'last_validated_at': fields.Datetime.now(), 'public_ip': ip})
        return {'lease': self._issue_lease(activation)}

    def _verify_fingerprint(self, activation, fingerprint, ip):
        if not isinstance(fingerprint, str) or not crypto.FINGERPRINT_RE.match(fingerprint):
            raise bad_request('Field "fingerprint" is not valid.')
        expected = activation.device_id.sudo().fingerprint_hash
        given = crypto.hash_fingerprint(self._hmac_key(), fingerprint)
        if not hmac.compare_digest(expected, given):
            self._autonomous_log(
                activation.license_id.id, 'fingerprint_mismatch', ip=ip,
                note='Presented fingerprint does not match the registered device',
                activation_id=activation.id, device_id=activation.device_id.id)
            raise SGError('sg.device.fingerprint_mismatch',
                          'This installation does not match the registered device.', 403)

    def status(self, activation, fingerprint, ip):
        if fingerprint:
            self._verify_fingerprint(activation, fingerprint, ip)
        lic = activation.license_id
        lic._sync_expiry()
        used = self._usage(lic)
        has_term = bool(lic.expires_on)
        return {
            'license': {
                'state': lic.state, 'type': lic.license_type,
                'starts_on': lic.starts_on and str(lic.starts_on) or None,
                'expires_on': lic.expires_on and str(lic.expires_on) or None,
                'valid_until': iso(lic._valid_until()) if has_term else None,
                'grace_until': iso(lic._grace_until()) if has_term else None,
                'days_remaining': lic.days_remaining,
                'offline_grace_days': lic.offline_grace_days,
            },
            'limits': {
                'devices': {'used': used['devices'], 'max': lic.max_devices},
                'browser': {'used': used['browser'], 'max': lic.max_browser},
                'agent': {'used': used['agent'], 'max': lic.max_agent},
            },
            'activation': {
                'product': activation.product, 'state': activation.state,
                'activated_at': iso(activation.activated_at),
                'last_validated_at': activation.last_validated_at and iso(
                    activation.last_validated_at) or None,
            },
            'device': {'name': activation.device_id.name, 'state': activation.device_id.state,
                       'assigned': bool(activation.device_id.employee_id)},
        }

    # ================================================================== device registration
    def register_device(self, activation, body, ip):
        """Verify the device fingerprint and refresh the descriptive device record."""
        self._verify_fingerprint(activation, body.get('fingerprint'), ip)
        name = self._text(body, 'device_name', 128)
        os_name = self._text(body, 'os', 64, required=False) or ''
        os_version = self._text(body, 'os_version', 64, required=False) or ''
        app_version = self._text(body, 'app_version', 32, required=False, regex=VERSION_RE)
        now = fields.Datetime.now()
        device = activation.device_id.sudo().with_context(tracking_disable=True)
        device.write({'name': name, 'os': os_name, 'os_version': os_version, 'last_seen': now,
                      'last_public_ip': ip})
        activation.sudo().write({'app_version': app_version or activation.app_version,
                                 'last_validated_at': now, 'public_ip': ip})
        activation.license_id._log('device_registered', actor_type='device', ip=ip,
                                   activation=activation, device=device,
                                   note='Fingerprint verified')
        return {'device': {'name': device.name, 'state': device.state,
                           'assigned': bool(device.employee_id),
                           'registered_at': iso(device.first_seen)},
                'activation': {'product': activation.product, 'state': activation.state}}

    # ================================================================== renewal verification
    def renewal_verify(self, activation, body, ip):
        known = body.get('known_valid_until')
        if known is not None and (not isinstance(known, str) or not ISO_RE.match(known)):
            raise bad_request('Field "known_valid_until" must be an ISO-8601 UTC timestamp.')
        lic = activation.license_id
        lic._sync_expiry()
        valid_until = iso(lic._valid_until())
        renewed = bool(known) and lic.state == 'active' and valid_until > known
        out = {'renewed': renewed, 'state': lic.state, 'valid_until': valid_until}
        if renewed:
            out['lease'] = self._issue_lease(activation)
        return out

    # ================================================================== deactivation
    def deactivate(self, activation, ip):
        activation._end('deactivated', 'Deactivated by the installation', actor_type='device',
                        ip=ip)
        return {}

    # ================================================================== admin revocation
    def admin_revoke(self, company, api_key, body, ip):
        """Remote revocation for administrators/automation, authenticated with an Odoo API key
        of a user in the licence-manager group who belongs to this company."""
        self._rl_check('admin_fail_ip', ip)
        try:
            if not isinstance(api_key, str) or len(api_key) < 16:
                raise SGError('sg.auth.invalid_api_key', 'Authentication failed.', 401)
            uid = self.env['res.users.apikeys'].sudo()._check_credentials(scope='rpc', key=api_key)
            if not uid:
                raise SGError('sg.auth.invalid_api_key', 'Authentication failed.', 401)
            user = self.env['res.users'].sudo().browse(uid)
            manager_group = self.env.ref(MANAGER_GROUP)
            if company not in user.company_ids or manager_group not in user.groups_id:
                raise SGError('sg.auth.forbidden', 'This key may not manage licences.', 403)
            public_id = self._text(body, 'license_id', 64, regex=re.compile(r'^[0-9a-f]{32}$'))
            reason = self._text(body, 'reason', 500, required=False)
        except SGError:
            self._rl_hit('admin_fail_ip', ip)
            raise
        lic = self.env['secure.guard.license'].sudo().with_context(active_test=False).search(
            [('public_id', '=', public_id), ('company_id', '=', company.id)], limit=1)
        if not lic:
            raise SGError('sg.license.not_found', 'Licence not found.', 404)
        closed = len(lic.activation_ids.filtered(lambda a: a.state == 'active'))
        lic.with_context(sg_actor_user=user.id, tracking_disable=True).action_revoke(
            reason or 'Revoked through the admin API')
        return {'license_id': lic.public_id, 'state': lic.state, 'revoked_activations': closed}
