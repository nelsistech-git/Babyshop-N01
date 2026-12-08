# -*- coding: utf-8 -*-
"""Business logic behind the browser-authentication REST API.

The HTTP layer (controllers/main.py) only parses requests and renders errors; every rule lives
here so it can be tested without HTTP. The caller has already authenticated the *installation*
(device token) and resolved the tenant ``company`` from the request, never from its body.

Security decisions worth knowing before changing anything
---------------------------------------------------------
* Unknown user, wrong password, over-limit unknown user and locked account are told apart
  only by the lock (423). Unknown IDs get the same counter-and-lock behaviour as real ones,
  and a dummy hash is computed, so neither the answer nor the timing reveals which IDs exist.
* The account state (suspended / disabled), the device grant and the licence are checked only
  *after* the password is proven right, so they cannot be probed anonymously.
* The failed-attempt counter is reset only when authentication completes (after MFA), never
  on a correct password alone, so a thief holding a password cannot farm unlimited MFA guesses.
* Tokens are opaque, hashed at rest (HMAC with a dedicated sub-key) and rotated on refresh;
  re-using a rotated refresh token ends the session and raises a high-severity alert.
* Every protected call re-checks account, device grant, installation and licence, so
  suspending a user or revoking a session takes effect on the very next request.
"""
import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, _, api, fields, models

from odoo.addons.secure_guard_license.models.errors import SGError, auth_failed, bad_request
from odoo.addons.secure_guard_license.models.license_service import iso

from . import auth_primitives as ap
from .browser_session import ACCESS_TTL
from odoo.addons.secure_guard_license.models.rpc_guard import service_only

_logger = logging.getLogger(__name__)

MAX_TICKET_ATTEMPTS = 5
FORGOT_COOLDOWN = 60
TOUCH_EVERY = 20                 # seconds: heartbeat writes are coalesced

# name -> (max hits, window seconds). Override: ir.config_parameter
# ``secure_guard_browser.rl.<name>`` = "<limit>/<window>". ``unknown_login`` comes from the policy.
RATE_LIMITS = {
    'login_fail_ip': (20, 600),
    'mfa_fail_ip': (20, 600),
    'change_fail_ip': (20, 600),
    'forgot_ip': (10, 600),
    'forgot_user': (3, 3600),
    'refresh_fail_ip': (30, 600),
    'session_fail_ip': (60, 300),
}
# state -> (end state, wording) used when a live session turns out to be unusable.
CLOSE_AS = {
    'expired': ('expired', 'Session reached its maximum length'),
    'idle': ('expired', 'Signed out after inactivity'),
    'blocked': ('revoked', 'The account is no longer active'),
    'device_revoked': ('revoked', 'The installation was revoked'),
    'device_unassigned': ('revoked', 'Device access was removed'),
    'license': ('revoked', 'The licence does not permit use'),
}


def invalid_credentials():
    return SGError('sg.auth.invalid_credentials', 'User ID or password is incorrect.', 401)


def locked(retry_after):
    return SGError('sg.auth.locked', 'This account is temporarily locked.', 423,
                   retry_after=max(1, int(retry_after)))


def disabled(reason):
    return SGError('sg.auth.disabled', 'This account is not enabled for the browser.', 403,
                   details={'reason': reason})


def session_invalid(reason):
    return SGError('sg.auth.session_invalid', 'Your session is no longer valid. Sign in again.',
                   401, details={'reason': reason})


def ticket_expired():
    return SGError('sg.auth.ticket_expired', 'This step timed out. Sign in again.', 401)


@service_only
class SecureGuardBrowserAuthService(models.AbstractModel):
    _name = 'secure.guard.browser.auth.service'
    _description = 'Secure Guard Browser Authentication Service'

    # ================================================================== plumbing
    def _lic(self):
        return self.env['secure.guard.license.service']

    def _key(self):
        return self.env['secure.guard.browser.session'].token_key()

    @staticmethod
    def _now():
        return fields.Datetime.now().replace(microsecond=0)

    def _policy(self, company):
        return self.env['secure.guard.browser.policy'].for_company(company)

    def _log(self, company, event, **kw):
        return self.env['secure.guard.browser.login.log'].record(company, event, **kw)

    def _alert(self, company, policy, kind, severity, title, message, **kw):
        return self.env['secure.guard.browser.alert'].raise_alert(
            company, kind, severity, title, message, policy=policy, **kw)

    @staticmethod
    def _require_browser(activation):
        if activation.product != 'browser':
            raise auth_failed()          # an Agent installation may not use the browser API

    # ---- rate limiting (same throttle table as the licence API; separate namespace)
    def _limit(self, name, policy=None):
        if name == 'unknown_login':
            return policy.max_failed_attempts, policy.lockout_minutes * 60
        raw = self.env['ir.config_parameter'].sudo().get_param('secure_guard_browser.rl.' + name)
        try:
            limit, window = (int(x) for x in raw.split('/'))
            return limit, window
        except (AttributeError, ValueError):
            return RATE_LIMITS[name]

    def _rl_check(self, name, ident, policy=None):
        limit, window = self._limit(name, policy)
        T = self.env['secure.guard.license.throttle']
        count, retry = T.sudo()._peek(T._key('b:' + name, ident), window)
        if count >= limit:
            raise SGError('sg.rate_limited', 'Too many attempts. Please wait.', 429,
                          retry_after=retry)
        return count

    def _rl_hit(self, name, ident, policy=None):
        """Persist a hit in its own transaction so it survives a rolled-back request."""
        _limit, window = self._limit(name, policy)
        with self.pool.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            T = env['secure.guard.license.throttle']
            return T._hit(T._key('b:' + name, ident), window)

    # ================================================================== failures
    def _ip_failure(self, company, policy, ip, event_hint):
        """One more failed sign-in from ``ip``: count it and detect password spraying."""
        if not ip:
            return
        self._rl_hit('login_fail_ip', ip)
        window = policy.failure_window_minutes * 60
        n = self.env['secure.guard.browser.login.log'].count_recent(
            company, ('login_failed', 'login_unknown', 'mfa_failed'), window, ip=ip)
        if n >= policy.alert_ip_threshold:
            self._alert(
                company, policy, 'ip_spray', 'high', _('Many failed sign-ins from %s', ip),
                _('%(n)d failed sign-in attempts from %(ip)s in the last %(m)d minutes, '
                  'across one or more accounts.', n=n, ip=ip, m=policy.failure_window_minutes),
                ip=ip, key='ip_spray:%s' % ip)

    def _unknown_user(self, company, policy, device, login_raw, ip):
        """Same counter, same lock, same wording as a real account. Always raises."""
        ap.dummy_verify()
        ident = '%d:%s' % (company.id, ap.normalize_login(login_raw) or 'malformed:%s' % ip)
        count, retry = self.env['secure.guard.license.throttle'].sudo()._peek(
            self.env['secure.guard.license.throttle']._key('b:unknown_login', ident),
            self._limit('unknown_login', policy)[1])
        if count >= self._limit('unknown_login', policy)[0]:
            self._log(company, 'login_locked', login=login_raw if isinstance(login_raw, str)
                      else None, device=device, ip=ip)
            self._ip_failure(company, policy, ip, 'login_locked')
            raise locked(retry)
        hits = self._rl_hit('unknown_login', ident, policy)
        self._log(company, 'login_unknown', login=login_raw if isinstance(login_raw, str)
                  else None, device=device, ip=ip)
        self._ip_failure(company, policy, ip, 'login_unknown')
        if hits >= self._limit('unknown_login', policy)[0]:
            raise locked(self._limit('unknown_login', policy)[1])
        raise invalid_credentials()

    def _register_failure(self, company, policy, user, device, ip, event='login_failed',
                          error=None):
        """Count a failed password/code for a real account; lock it when the limit is hit."""
        now = self._now()
        cut = now - timedelta(minutes=policy.failure_window_minutes)
        cr = self.env.cr
        cr.execute(
            'UPDATE secure_guard_browser_user SET '
            'failed_attempts = CASE WHEN last_failed_at IS NULL OR last_failed_at < %(cut)s '
            'THEN 1 ELSE failed_attempts + 1 END, last_failed_at = %(now)s '
            'WHERE id = %(id)s RETURNING failed_attempts', {'cut': cut, 'now': now, 'id': user.id})
        failures = cr.fetchone()[0]
        user.invalidate_recordset(['failed_attempts', 'last_failed_at'])
        self._log(company, event, user=user, device=device, ip=ip)
        self._ip_failure(company, policy, ip, event)
        if failures >= policy.max_failed_attempts:
            until = now + timedelta(minutes=policy.lockout_minutes)
            cr.execute('UPDATE secure_guard_browser_user SET locked_until = %s WHERE id = %s',
                       [until, user.id])
            user.invalidate_recordset(['locked_until'])
            self._log(company, 'account_locked', user=user, device=device, ip=ip,
                      reason='%d failed attempts' % failures)
            self._alert(
                company, policy, 'lockout', 'high', _('Account locked: %s', user.login),
                _('%(login)s was locked for %(m)d minutes after %(n)d failed attempts '
                  '(last from %(ip)s).', login=user.login, m=policy.lockout_minutes, n=failures,
                  ip=ip or '-'), user=user, ip=ip, device=device,
                key='lockout:%d' % user.id)
            raise locked(policy.lockout_minutes * 60)
        if failures >= policy.alert_after_failures:
            self._alert(
                company, policy, 'failed_logins', 'medium',
                _('Repeated failed sign-ins: %s', user.login),
                _('%(n)d consecutive failed attempts on %(login)s (last from %(ip)s).',
                  n=failures, login=user.login, ip=ip or '-'),
                user=user, ip=ip, device=device, key='failed:%d' % user.id)
        raise error or invalid_credentials()

    def _gate(self, company, policy, user, activation, ip):
        """Account, licence, device and temporary-password checks (after a proven factor)."""
        device = activation.device_id.sudo()
        if user.state != 'active' or not user.active:
            suspended = user.state == 'suspended'
            self._log(company, 'login_suspended' if suspended else 'login_disabled', user=user,
                      device=device, ip=ip)
            if user.state in ('suspended', 'disabled'):
                self._alert(
                    company, policy, 'suspended_attempt', 'medium',
                    _('Sign-in attempt on a %(state)s account: %(login)s',
                      state=user.state, login=user.login),
                    _('The correct password for %(login)s was used while the account is '
                      '%(state)s (from %(ip)s). Either the person is trying again, or the '
                      'password is known to someone else.', login=user.login,
                      state=user.state, ip=ip or '-'),
                    user=user, ip=ip, device=device, key='blocked:%d' % user.id)
            raise disabled('suspended' if suspended else 'disabled')
        lic = activation.license_id.sudo()
        lic._sync_expiry()
        err = self._lic()._license_state_error(lic)
        if err:
            self._log(company, 'login_license', user=user, device=device, ip=ip,
                      reason=err.code)
            raise err
        if not user._device_allowed(device):
            self._log(company, 'login_device', user=user, device=device, ip=ip)
            self._alert(
                company, policy, 'device_denied', 'medium',
                _('Sign-in from an unassigned device: %s', user.login),
                _('%(login)s used the correct password on %(dev)s, which is not assigned to '
                  'this user.', login=user.login, dev=device.name),
                user=user, ip=ip, device=device, key='device:%d:%d' % (user.id, device.id))
            raise SGError('sg.device.not_authorised', 'This device is not authorised.', 403,
                          details={'state': 'pending'})
        if (user.must_change_password and user.temp_password_expires
                and user.temp_password_expires < self._now()):
            self._log(company, 'login_temp_expired', user=user, device=device, ip=ip)
            raise SGError('sg.auth.password_expired',
                          'Your temporary password has expired. Ask your administrator for a '
                          'new one.', 403)

    # ================================================================== login
    def login(self, company, activation, body, ip):
        self._require_browser(activation)
        self._rl_check('login_fail_ip', ip)
        policy = self._policy(company)
        device = activation.device_id.sudo()
        login_raw, password = body.get('user_id'), body.get('password')
        login = ap.normalize_login(login_raw) if isinstance(login_raw, str) else None
        shape_ok = isinstance(password, str) and 0 < len(password) <= ap.MAX_VERIFY_LEN
        user = self.env['secure.guard.browser.user'].sudo().with_context(active_test=False)
        user = user.search([('company_id', '=', company.id), ('login', '=', login)], limit=1) \
            if login else user.browse()
        if not user:
            self._unknown_user(company, policy, device, login_raw, ip)     # raises
        now = self._now()
        if user.locked_until and user.locked_until > now:
            self._log(company, 'login_locked', user=user, device=device, ip=ip)
            self._rl_hit('login_fail_ip', ip)
            raise locked((user.locked_until - now).total_seconds())
        stored = user.password_hash
        ok = bool(stored) and shape_ok and ap.verify_password(stored, password)
        if not stored or not shape_ok:
            ap.dummy_verify()
        if not ok:
            self._register_failure(company, policy, user, device, ip)      # raises
        if ap.needs_rehash(stored):
            user.write({'password_hash': ap.hash_password(password)})      # silent upgrade
        self._gate(company, policy, user, activation, ip)
        if user.mfa_enabled:
            token = self.env['secure.guard.browser.ticket'].issue(
                self._key(), user, activation, 'mfa')
            self._log(company, 'mfa_required', user=user, device=device, ip=ip)
            return {'status': 'mfa_required', 'mfa_ticket': token}
        return self._after_authentication(company, policy, user, activation, ip)

    def _after_authentication(self, company, policy, user, activation, ip):
        """Both factors are proven: reset the counter, then password change or session."""
        user.write({'failed_attempts': 0, 'last_failed_at': False, 'locked_until': False})
        reason = None
        if user.must_change_password:
            reason = 'temporary'
        elif policy.max_age_days and user.password_changed_at and \
                self._now() > user.password_changed_at + timedelta(days=policy.max_age_days):
            reason = 'expired'
        if reason:
            token = self.env['secure.guard.browser.ticket'].issue(
                self._key(), user, activation, 'pwchange', reason=reason)
            return {'status': 'password_change_required', 'change_ticket': token,
                    'reason': reason, 'policy': policy.rules_for_client()}
        return self._open_session(company, policy, user, activation, ip)

    def _open_session(self, company, policy, user, activation, ip):
        session, access, refresh = self.env['secure.guard.browser.session'].open_session(
            user, activation, ip, policy)
        user.write({'last_login_at': self._now(), 'last_login_ip': (ip or '')[:64] or False})
        self._log(company, 'login_ok', user=user, device=activation.device_id.sudo(),
                  session=session, ip=ip)
        return {'status': 'ok', 'session': self._session_dict(session, access, refresh),
                'user': {'display_name': user.name, 'login': user.login}}

    def _session_dict(self, session, access, refresh):
        now = self._now()
        return {
            'access_token': access, 'refresh_token': refresh,
            'expires_in': max(1, int((session.access_expires_at - now).total_seconds())),
            'idle_timeout_seconds': session.idle_timeout_s,
            'session_expires_at': iso(session.expires_at),
        }

    # ================================================================== MFA
    def mfa_verify(self, company, activation, body, ip):
        self._require_browser(activation)
        self._rl_check('mfa_fail_ip', ip)
        lic = self._lic()
        token = lic._text(body, 'mfa_ticket', 128)
        code = lic._text(body, 'code', 16)
        ticket = self.env['secure.guard.browser.ticket'].find(
            self._key(), token, 'mfa', activation, company)
        if not ticket:
            self._rl_hit('mfa_fail_ip', ip)
            raise SGError('sg.auth.mfa_expired', 'Verification timed out. Sign in again.', 401)
        if ticket._bump_attempts() > MAX_TICKET_ATTEMPTS:
            ticket._consume()
            raise SGError('sg.auth.mfa_expired', 'Verification timed out. Sign in again.', 401)
        policy = self._policy(company)
        user = ticket.user_id.sudo()
        device = activation.device_id.sudo()
        now = self._now()
        if user.locked_until and user.locked_until > now:
            self._log(company, 'login_locked', user=user, device=device, ip=ip)
            raise locked((user.locked_until - now).total_seconds())
        self._gate(company, policy, user, activation, ip)
        if not user._mfa_check(code):
            self._register_failure(
                company, policy, user, device, ip, event='mfa_failed',
                error=SGError('sg.auth.mfa_invalid', 'That code is not valid.', 401))
        if not ticket._consume():
            raise SGError('sg.auth.mfa_expired', 'Verification timed out. Sign in again.', 401)
        self._log(company, 'mfa_ok', user=user, device=device, ip=ip)
        return self._after_authentication(company, policy, user, activation, ip)

    # ================================================================== password change
    def password_change(self, company, activation, body, ip):
        self._require_browser(activation)
        self._rl_check('change_fail_ip', ip)
        lic = self._lic()
        token = lic._text(body, 'change_ticket', 128)
        new_password = body.get('new_password')
        if not isinstance(new_password, str) or not new_password:
            raise bad_request('Field "new_password" is required.')
        ticket = self.env['secure.guard.browser.ticket'].find(
            self._key(), token, 'pwchange', activation, company)
        if not ticket:
            self._rl_hit('change_fail_ip', ip)
            raise ticket_expired()
        if ticket._bump_attempts() > MAX_TICKET_ATTEMPTS:
            ticket._consume()
            raise ticket_expired()
        policy = self._policy(company)
        user = ticket.user_id.sudo()
        self._gate(company, policy, user, activation, ip)
        forbid = [user.login] + (user.name or '').replace('.', ' ').split() + \
            (user.employee_id.name or '').split()
        problems = policy.validate(new_password, forbid=forbid)
        if not problems and user._password_reused(new_password, policy):
            problems.append('You cannot reuse your current or a recent password.')
        if problems:
            raise SGError('sg.auth.password_policy',
                          'The new password does not meet the security policy.', 422,
                          details={'violations': problems})
        if not ticket._consume():
            raise ticket_expired()
        user._set_password(new_password, policy, temporary=False)
        user._revoke_sessions('Password changed', ip=ip)
        self._log(company, 'password_changed', user=user, device=activation.device_id.sudo(),
                  ip=ip)
        return self._open_session(company, policy, user, activation, ip)

    def password_forgot(self, company, activation, body, ip):
        """Always the same answer. A real, active account gets a request administrators see."""
        self._require_browser(activation)
        self._rl_check('forgot_ip', ip)
        self._rl_hit('forgot_ip', ip)
        login = ap.normalize_login(body.get('user_id')) if isinstance(
            body.get('user_id'), str) else None
        if login:
            user = self.env['secure.guard.browser.user'].sudo().search(
                [('company_id', '=', company.id), ('login', '=', login),
                 ('state', '=', 'active')], limit=1)
            ident = '%d:%s' % (company.id, login)
            if user and self._rl_hit('forgot_user', ident) <= self._limit('forgot_user')[0]:
                policy = self._policy(company)
                device = activation.device_id.sudo()
                self._log(company, 'password_forgot', user=user, device=device, ip=ip)
                self._alert(
                    company, policy, 'reset_request', 'low',
                    _('Password help requested: %s', user.login),
                    _('%(login)s asked for password help from %(dev)s. Verify the person, '
                      'then use "Reset Password" on the browser user.', login=user.login,
                      dev=device.name),
                    user=user, ip=ip, device=device, key='reset:%d' % user.id)
        return {'cooldown_seconds': FORGOT_COOLDOWN}, 202

    # ================================================================== sessions
    def _close_unusable(self, session, reason, ip):
        end_state, wording = CLOSE_AS.get(reason, ('revoked', 'Session is no longer valid'))
        session._end(end_state, wording, ip=ip)

    def _check_live(self, session, ip):
        """Raise session_invalid (closing the session) unless it is fully usable."""
        now = self._now()
        reason = session.invalid_reason(now)
        if not reason:
            lic = session.activation_id.sudo().license_id.sudo()
            lic._sync_expiry()
            if self._lic()._license_state_error(lic):
                reason = 'license'
        if reason:
            self._close_unusable(session, reason, ip)
            raise session_invalid(reason)

    def _find_by_access(self, company, token):
        if not ap.token_well_formed(token, ap.ACCESS_PREFIX):
            return self.env['secure.guard.browser.session']
        return self.env['secure.guard.browser.session'].sudo().search(
            [('access_hash', '=', ap.hash_token(self._key(), token)),
             ('company_id', '=', company.id)], limit=1)

    def load_session(self, company, token, ip, touch=False):
        """Access token -> live session, or the right error. The gate for protected calls."""
        self._rl_check('session_fail_ip', ip)
        session = self._find_by_access(company, token)
        if not session:
            self._rl_hit('session_fail_ip', ip)
            raise session_invalid('invalid')
        self._check_live(session, ip)
        now = self._now()
        if now >= session.access_expires_at:
            raise SGError('sg.auth.token_expired', 'The access token has expired.', 401)
        if touch and (now - session.last_seen_at).total_seconds() >= TOUCH_EVERY:
            session.write({'last_seen_at': now})
        return session

    def _status_dict(self, session):
        now = self._now()
        return {
            'state': 'active',
            'user': {'display_name': session.user_id.name, 'login': session.user_id.login},
            'expires_at': iso(session.expires_at),
            'idle_expires_at': iso(session.last_seen_at + timedelta(
                seconds=session.idle_timeout_s)),
            'access_expires_in': max(0, int((session.access_expires_at - now).total_seconds())),
        }

    def session_status(self, company, token, ip, heartbeat=False):
        session = self.load_session(company, token, ip, touch=heartbeat)
        return self._status_dict(session)

    def client_config(self, company, token, ip):
        session = self.load_session(company, token, ip, touch=True)
        out = self.env['secure.guard.browser.config'].client_config(company)
        out['idle_timeout_seconds'] = session.idle_timeout_s
        return out

    def logout(self, company, token, ip):
        """Idempotent and silent: it never says whether the token was valid."""
        session = self._find_by_access(company, token)
        if session and session.state == 'active':
            session._end('closed', 'Signed out by the user', ip=ip)
        return {}

    def refresh(self, company, activation, body, ip):
        self._require_browser(activation)
        self._rl_check('refresh_fail_ip', ip)
        token = body.get('refresh_token')
        if not ap.token_well_formed(token, ap.REFRESH_PREFIX):
            self._rl_hit('refresh_fail_ip', ip)
            raise session_invalid('invalid')
        key = self._key()
        digest = ap.hash_token(key, token)
        Session = self.env['secure.guard.browser.session'].sudo()
        session = Session.search([('refresh_hash', '=', digest),
                                  ('company_id', '=', company.id)], limit=1)
        if not session:
            stolen = Session.search([('prev_refresh_hash', '=', digest),
                                     ('company_id', '=', company.id)], limit=1)
            if stolen:
                self._refresh_reuse(company, stolen, ip)
            self._rl_hit('refresh_fail_ip', ip)
            raise session_invalid('invalid')
        if session.activation_id != activation:
            self._rl_hit('refresh_fail_ip', ip)
            raise session_invalid('invalid')       # a refresh token only works on its device
        self._check_live(session, ip)
        now = self._now()
        access, refresh = ap.new_token(ap.ACCESS_PREFIX), ap.new_token(ap.REFRESH_PREFIX)
        access_expires = min(now + timedelta(seconds=ACCESS_TTL), session.expires_at)
        self.env.cr.execute(
            "UPDATE secure_guard_browser_session SET access_hash = %s, refresh_hash = %s, "
            "prev_refresh_hash = %s, access_expires_at = %s, last_seen_at = %s, "
            "refresh_count = refresh_count + 1 WHERE id = %s AND refresh_hash = %s "
            "AND state = 'active' RETURNING id",
            [ap.hash_token(key, access), ap.hash_token(key, refresh), digest, access_expires,
             now, session.id, digest])
        if not self.env.cr.fetchone():                # lost a race with a parallel refresh
            raise session_invalid('invalid')
        session.invalidate_recordset()
        return {'session': self._session_dict(session, access, refresh)}

    def _refresh_reuse(self, company, session, ip):
        """An already-rotated refresh token came back: someone else holds a copy."""
        policy = self._policy(company)
        session._end('revoked', 'Refresh token reuse detected', ip=ip)
        user = session.user_id.sudo()
        self._log(company, 'refresh_reuse', user=user, device=session.device_id.sudo(),
                  session=session, ip=ip)
        self._alert(
            company, policy, 'refresh_reuse', 'high', _('Session token reuse: %s', user.login),
            _('A refresh token that had already been replaced was presented for %(login)s '
              '(from %(ip)s). The session was revoked: a copy of the token may have been '
              'stolen.', login=user.login, ip=ip or '-'),
            user=user, ip=ip, device=session.device_id.sudo(), key='reuse:%d' % user.id)
        raise session_invalid('reuse')
