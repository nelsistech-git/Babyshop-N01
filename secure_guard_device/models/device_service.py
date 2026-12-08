# -*- coding: utf-8 -*-
"""Business logic behind the device REST API (/sg/api/v1/devices/*, /agent/updates/*).

Controllers only parse and render; every rule lives here so it can be tested without HTTP.

Rules that matter most
----------------------
* The caller is always an *authenticated installation* (device token, Ed25519
  challenge-response, from the licence module); its tenant comes from the token, never from the
  request body. Every search carries that company.
* Only an agent installation (``product == 'agent'``) may use these endpoints.
* Nothing but a description of the computer is accepted until an owner has approved it. The
  data endpoints (heartbeat, health, policy, policy acknowledgement) refuse with
  ``sg.device.not_approved`` and the refusal is logged (once an hour per computer and endpoint).
* A revoked installation can only ask what its own state is.
"""
import base64
import logging

from psycopg2 import IntegrityError

from odoo import SUPERUSER_ID, _, api, fields, models

from odoo.addons.secure_guard_license.models.errors import SGError, bad_request

from . import crypto_bridge, device_logic
from odoo.addons.secure_guard_license.models.rpc_guard import service_only

_logger = logging.getLogger(__name__)

VERSION_RE = device_logic.VERSION_RE
RATE_LIMITS = {'register': (20, 600), 'api': (240, 300), 'health': (30, 300),
               'updates': (20, 3600), 'download': (6, 3600)}


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


@service_only
class SecureGuardDeviceService(models.AbstractModel):
    _name = 'secure.guard.device.service'
    _description = 'Secure Guard Device Service'

    # ================================================================== plumbing
    def _limit(self, name):
        raw = self.env['ir.config_parameter'].sudo().get_param('secure_guard_device.rl.' + name)
        try:
            limit, window = (int(x) for x in raw.split('/'))
            return limit, window
        except (AttributeError, ValueError):
            return RATE_LIMITS[name]

    def _rate(self, name, ident):
        """Count one call and refuse when the budget is spent. The hit is stored in its own
        transaction so it survives a rolled-back request."""
        limit, window = self._limit(name)
        Throttle = self.env['secure.guard.license.throttle']
        key = Throttle._key('dev-' + name, ident)
        count, retry = Throttle.sudo()._peek(key, window)
        if count >= limit:
            raise SGError('sg.rate_limited', 'Too many requests. Please wait.', 429,
                          retry_after=retry)
        self._hit_autonomous(key, window)

    def _hit_autonomous(self, key, window):
        with self.pool.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            return env['secure.guard.license.throttle']._hit(key, window)

    def _autonomous_log(self, device_id, event, ip=None, note=None, details=None):
        """Log in a separate transaction: a refusal must be recorded even though the request is
        rejected (and rolled back)."""
        with self.pool.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env['secure.guard.device.log'].record(
                env['secure.guard.device'].browse(device_id), event, actor_type='device', ip=ip,
                note=note, details=details)

    def _log_once_per_hour(self, device, endpoint, event, ip, note):
        Throttle = self.env['secure.guard.license.throttle']
        key = Throttle._key('dev-refused', '%s|%s|%s' % (device.id, endpoint, event))
        if self._hit_autonomous(key, 3600) == 1:
            self._autonomous_log(device.id, event, ip=ip, note=note)

    @staticmethod
    def _server_now():
        return fields.Datetime.now().replace(microsecond=0)

    def _common(self, company, activation, ip, *, allow_unregistered=False):
        """Checks shared by every endpoint -> the device registry row (or empty)."""
        if activation.product != 'agent':
            raise SGError('sg.device.wrong_product',
                          'This credential belongs to another product.', 403)
        self._rate('api', activation.install_id)
        lic = activation.license_id
        lic._sync_expiry()
        err = self.env['secure.guard.license.service']._license_state_error(lic)
        if err:
            raise err
        device = self.env['secure.guard.device'].sudo().search(
            [('license_device_id', '=', activation.device_id.id),
             ('company_id', '=', company.id)], limit=1)
        if not device and not allow_unregistered:
            raise SGError('sg.device.not_registered',
                          'This computer is not registered yet. Register it first.', 409)
        return device

    def _require_approved(self, device, ip, endpoint):
        if not device_logic.may_send_data(device.state):
            self._log_once_per_hour(
                device, endpoint, 'upload_refused', ip,
                'Refused %s while the computer was %s' % (endpoint, device.state))
            raise SGError('sg.device.not_approved',
                          'This computer has not been approved by its owner.', 403,
                          details={'state': device.state})

    def _touch(self, device, ip, app_version=None):
        vals = {'last_connection': self._server_now(), 'presence': 'online', 'public_ip': ip}
        if app_version:
            vals['agent_version'] = app_version
        device.sudo().with_context(tracking_disable=True).write(vals)

    @staticmethod
    def _version_field(body, key):
        value = body.get(key)
        if value is None:
            return None
        if not isinstance(value, str) or not VERSION_RE.match(value):
            raise bad_request('Field "%s" is not a valid version.' % key)
        return value

    def _view(self, device, activation, extra=None):
        company = device.company_id.sudo()
        out = {
            'device_id': activation.install_id, 'code': device.code, 'name': device.name,
            'state': device.state, 'status': device.display_status,
            'assigned': bool(device.employee_id), 'office': device.office_id.name or None,
            'registered_at': device.registered_at and _iso(device.registered_at) or None,
            'poll_seconds': company.sg_agent_heartbeat_seconds,
            'server_time': _iso(self._server_now()),
        }
        if extra:
            out.update(extra)
        return out

    # ================================================================== register
    def register(self, company, activation, body, ip):
        """First call of a new installation. Creates the registry row in state *pending*, or
        refreshes the description of a known computer. Never changes the approval state."""
        self._rate('register', activation.install_id)
        if activation.product != 'agent':
            raise SGError('sg.device.wrong_product',
                          'This credential belongs to another product.', 403)
        if activation.state != 'active':
            raise SGError('sg.device.auth_failed', 'Device authentication failed.', 401)
        name = device_logic.clean_text(body.get('device_name'), 128)
        if not name:
            raise bad_request('Field "device_name" is not valid.')
        os_name = device_logic.clean_text(body.get('os'), 64) or ''
        os_version = device_logic.clean_text(body.get('os_version'), 64) or ''
        app_version = self._version_field(body, 'app_version')
        # Verifies the fingerprint against the activated device and refreshes the licensed
        # device (name/OS/last seen). A mismatch raises sg.device.fingerprint_mismatch.
        self.env['secure.guard.license.service'].register_device(
            activation, dict(body, device_name=name, os=os_name, os_version=os_version,
                             app_version=app_version), ip)
        device = self._common(company, activation, ip, allow_unregistered=True)
        Device = self.env['secure.guard.device'].sudo().with_context(tracking_disable=True)
        now = self._server_now()
        created = False
        if not device:
            device = Device.create({
                'name': name, 'license_device_id': activation.device_id.id,
                'registered_at': now, 'last_connection': now, 'presence': 'online',
                'public_ip': ip, 'agent_version': app_version or False, 'state': 'pending',
            })
            created = True
            self.env['secure.guard.device.log'].record(
                device, 'registered', actor_type='device', ip=ip,
                note='%s, %s %s' % (name, os_name, os_version),
                details={'agent_version': app_version, 'install': activation.install_id})
            self._notify_owners(device)
        else:
            changed = {k: v for k, v in (('name', name), ('agent_version', app_version))
                       if v and device[k] != v}
            device.write(dict(changed, last_connection=now, presence='online', public_ip=ip))
            if changed:
                self.env['secure.guard.device.log'].record(
                    device, 'details_updated', actor_type='device', ip=ip,
                    details={k: v for k, v in changed.items()})
        return self._view(device, activation, {'created': created})

    def _notify_owners(self, device):
        """Ask the owners to decide. Best effort: a mail problem must never fail registration."""
        try:
            with self.env.cr.savepoint():
                group = self.env.ref('secure_guard_device.group_device_owner')
                users = group.users.filtered(
                    lambda u: u.active and not u.share and device.company_id in u.company_ids)
                for user in users:
                    device.activity_schedule(
                        'mail.mail_activity_data_todo', user_id=user.id,
                        summary=_('Approve new computer: %s', device.name),
                        note=_('A computer registered itself and is waiting for approval. '
                               'Assign an employee and an office, then approve or reject it.'))
        except Exception:  # noqa: BLE001
            _logger.exception('Secure Guard: could not notify owners about device %s', device.id)

    # ================================================================== me
    def me(self, company, activation, body, ip):
        """The installation asks what its own state is. Allowed in every state, including after
        revocation - that is how an agent learns it must stop and wipe its credentials."""
        if activation.product != 'agent':
            raise SGError('sg.device.wrong_product',
                          'This credential belongs to another product.', 403)
        self._rate('api', activation.install_id)
        if activation.state == 'revoked':
            device = self.env['secure.guard.device'].sudo().search(
                [('license_device_id', '=', activation.device_id.id)], limit=1)
            if device:
                self._log_once_per_hour(device, 'me', 'reconnected_after_revoke', ip,
                                        'Revoked installation asked for its status')
            return {'state': 'revoked', 'status': 'revoked', 'device_id': activation.install_id,
                    'server_time': _iso(self._server_now())}
        device = self._common(company, activation, ip, allow_unregistered=True)
        if not device:
            return {'state': 'unregistered', 'status': 'unregistered',
                    'device_id': activation.install_id,
                    'server_time': _iso(self._server_now())}
        self._touch(device, ip)
        return self._view(device, activation, {
            'license_state': activation.license_id.state,
            'policy_version': device.policy_version if device.state == 'approved' else 0,
        })

    # ================================================================== heartbeat
    def heartbeat(self, company, activation, body, ip):
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'heartbeat')
        self._touch(device, ip, self._version_field(body, 'app_version'))
        version = device._current_policy_version(activation)
        return self._view(device, activation, {'policy_version': version})

    # ================================================================== health
    def health(self, company, activation, body, ip):
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'health')
        self._rate('health', activation.install_id)
        now = self._server_now()
        try:
            clean = device_logic.sanitize_health(body, now)
        except device_logic.HealthError as exc:
            raise bad_request('Health report rejected: %s.' % exc) from None
        Health = self.env['secure.guard.device.health'].sudo()
        if Health.search_count([('device_id', '=', device.id),
                                ('collected_at', '=', clean['collected_at'])]):
            return {'accepted': True, 'duplicate': True}
        delay = max(0, int((now - clean['collected_at']).total_seconds()))
        try:
            with self.env.cr.savepoint():
                Health.create(self._health_vals(device, clean, now, delay))
        except IntegrityError:
            return {'accepted': True, 'duplicate': True}
        device.with_context(tracking_disable=True).write({
            'last_health_at': clean['collected_at'],
            'last_uptime_seconds': clean.get('uptime_seconds', 0),
            'last_disk_free_percent': clean.get('disk_free_percent', 0.0),
            'last_memory_used_percent': clean.get('memory_used_percent', 0.0),
            'last_cpu_load_percent': clean.get('cpu_load_percent', 0.0),
            'last_pending_reboot': clean.get('pending_reboot', False),
        })
        self._touch(device, ip, clean.get('agent_version'))
        return {'accepted': True, 'duplicate': False}

    @staticmethod
    def _health_vals(device, clean, now, delay):
        return {
            'device_id': device.id, 'collected_at': clean['collected_at'], 'received_at': now,
            'delay_seconds': delay, 'uptime_seconds': clean.get('uptime_seconds', 0),
            'disk_free_percent': clean.get('disk_free_percent', 0.0),
            'memory_used_percent': clean.get('memory_used_percent', 0.0),
            'cpu_load_percent': clean.get('cpu_load_percent', 0.0),
            'pending_reboot': clean.get('pending_reboot', False),
            'os_version': clean.get('os_version') or False,
            'agent_version': clean.get('agent_version') or False,
        }

    # ================================================================== policy
    def policy(self, company, activation, body, ip):
        """The device's signed policy.

        ``have_version`` (and ``have_not_after``, the end of the validity window of the policy the
        agent holds) let the agent skip the download: ``{"unchanged": true}`` is answered while
        the version is current and more than half of the validity window is left. Otherwise the
        policy is (re-)signed - same version when only the window moved.
        """
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'policy')
        have = body.get('have_version')
        try:
            have = int(have) if have not in (None, '') else 0
        except (TypeError, ValueError):
            raise bad_request('Field "have_version" must be an integer.') from None
        have_not_after = body.get('have_not_after')
        if have_not_after is not None and not (
                isinstance(have_not_after, str) and device_logic.ISO_Z.match(have_not_after)):
            raise bad_request('Field "have_not_after" must be an ISO-8601 UTC time.')
        now = self._server_now()
        company = company.sudo()
        company._sg_ensure_signing_key()
        version = device._current_policy_version(activation, now)
        if have == version and have_not_after and not device_logic.policy_needs_resign(
                have_not_after, now, company.sg_policy_validity_hours):
            return {'unchanged': True, 'version': version}
        pol = device._policy_body(activation, now)
        pol['version'] = version
        signed = crypto_bridge.sign_lease(company._sg_signing_private_der(),
                                          company.sg_signing_key_id, pol)
        return {'policy': signed}

    def policy_ack(self, company, activation, body, ip):
        device = self._common(company, activation, ip)
        self._require_approved(device, ip, 'policy_ack')
        version = body.get('version')
        if isinstance(version, bool) or not isinstance(version, int) or not (
                1 <= version <= device.policy_version):
            raise bad_request('Field "version" is not a policy version issued to this computer.')
        if version != device.policy_applied_version:
            device.with_context(tracking_disable=True).write({
                'policy_applied_version': version, 'policy_applied_on': self._server_now()})
            self.env['secure.guard.device.log'].record(
                device, 'policy_applied', actor_type='device', ip=ip,
                note=_('Policy version %s', version), details={'version': version})
        return {}

    # ================================================================== updates
    def updates_check(self, company, activation, body, ip):
        """Signed release metadata. Offered in every state except revoked: a computer that is
        waiting for approval must still be able to receive a fixed agent."""
        device = self._common(company, activation, ip, allow_unregistered=True)
        self._rate('updates', activation.install_id)
        platform = body.get('platform')
        if platform not in device_logic.PLATFORMS:
            raise bad_request('Field "platform" must be windows or macos.')
        current = self._version_field(body, 'current') or '0.0.0'
        channel = body.get('channel') or 'stable'
        if channel not in device_logic.CHANNELS:
            raise bad_request('Field "channel" is not valid.')
        rel, mandatory = device_logic.select_release(
            self.env['secure.guard.agent.release']._published_for(company), platform, current,
            channel)
        if not rel:
            return {'update_available': False, 'server_time': _iso(self._server_now())}
        company = company.sudo()
        company._sg_ensure_signing_key()
        meta = device_logic.release_body(company.sg_tenant_slug, rel, self._server_now())
        meta['mandatory'] = bool(mandatory)
        signed = crypto_bridge.sign_lease(company._sg_signing_private_der(),
                                          company.sg_signing_key_id, meta)
        return {'update_available': True, 'release': signed}

    def update_download(self, company, activation, release_id, ip):
        """-> (bytes, filename). Only releases that are published for this tenant."""
        self._common(company, activation, ip, allow_unregistered=True)
        self._rate('download', activation.install_id)
        rel = self.env['secure.guard.agent.release'].sudo().search([
            ('id', '=', release_id), ('company_id', '=', company.id),
            ('state', '=', 'published')], limit=1)
        if not rel:
            raise SGError('sg.update.not_found', 'That update is not available.', 404)
        raw = base64.b64decode(rel.package or b'')
        device = self.env['secure.guard.device'].sudo().search(
            [('license_device_id', '=', activation.device_id.id)], limit=1)
        if device:
            self.env['secure.guard.device.log'].record(
                device, 'update_downloaded', actor_type='device', ip=ip,
                note='%s %s' % (rel.platform, rel.version),
                details={'release': rel.id, 'sha256': rel.sha256})
        return raw, rel.package_name or ('agent-%s' % rel.version)
