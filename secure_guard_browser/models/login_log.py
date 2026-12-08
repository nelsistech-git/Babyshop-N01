# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from . import auth_primitives as ap

EVENTS = [
    # sign-in attempts
    ('login_ok', 'Signed in'),
    ('login_failed', 'Wrong password'),
    ('login_unknown', 'Unknown user ID'),
    ('login_locked', 'Blocked: account locked'),
    ('login_suspended', 'Blocked: account suspended'),
    ('login_disabled', 'Blocked: account not enabled'),
    ('login_device', 'Blocked: device not authorised'),
    ('login_license', 'Blocked: licence'),
    ('login_temp_expired', 'Blocked: temporary password expired'),
    # second factor
    ('mfa_required', 'Verification code requested'),
    ('mfa_ok', 'Verification code accepted'),
    ('mfa_failed', 'Verification code rejected'),
    # passwords
    ('password_changed', 'Password changed by the user'),
    ('password_reset', 'Password reset by administrator'),
    ('password_forgot', 'Password help requested'),
    # sessions
    ('logout', 'Signed out'),
    ('session_expired', 'Session expired'),
    ('session_revoked', 'Session revoked'),
    ('refresh_reuse', 'Session token reuse detected'),
    # account administration
    ('user_activated', 'Account activated'),
    ('user_suspended', 'Account suspended'),
    ('user_resumed', 'Account resumed'),
    ('user_disabled', 'Account disabled'),
    ('account_locked', 'Account locked (failed attempts)'),
    ('account_unlocked', 'Account unlocked'),
    ('mfa_enabled', 'MFA enabled'),
    ('mfa_disabled', 'MFA disabled'),
    ('device_granted', 'Device access granted'),
    ('device_removed', 'Device access removed'),
]
FAILURE_EVENTS = {
    'login_failed', 'login_unknown', 'login_locked', 'login_suspended', 'login_disabled',
    'login_device', 'login_license', 'login_temp_expired', 'mfa_failed', 'refresh_reuse',
}
SUCCESS_EVENTS = {'login_ok', 'mfa_ok', 'password_changed'}
# Events that count as one more failed *sign-in* from an address (password spraying).
SPRAY_EVENTS = ('login_failed', 'login_unknown', 'mfa_failed')


class SecureGuardBrowserLoginLog(models.Model):
    """Append-only history of sign-ins and account events.

    Rows are created by code only (``record``) and can never be edited or deleted through the
    ORM. Old rows are removed by the retention cron with SQL, which is the only supported way.
    The password a person types is never stored; an unknown User ID is stored only when it
    has the shape of a valid ID (people sometimes type their password into the ID field).
    """

    _name = 'secure.guard.browser.login.log'
    _description = 'Secure Guard Browser Login History'
    _order = 'id desc'

    at = fields.Datetime(string='Date', required=True, readonly=True, index=True)
    event = fields.Selection(EVENTS, required=True, readonly=True, index=True)
    outcome = fields.Selection(
        [('success', 'Success'), ('failure', 'Failure'), ('info', 'Information')],
        required=True, readonly=True, index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True,
                                 ondelete='cascade')
    user_id = fields.Many2one('secure.guard.browser.user', string='Browser user', readonly=True,
                              index=True, ondelete='set null')
    login_attempted = fields.Char(string='User ID entered', readonly=True)
    device_id = fields.Many2one('secure.guard.license.device', string='Device', readonly=True,
                                ondelete='set null')
    session_id = fields.Many2one('secure.guard.browser.session', string='Session',
                                 readonly=True, ondelete='set null')
    actor_user_id = fields.Many2one('res.users', string='Done by', readonly=True,
                                    ondelete='set null')
    ip = fields.Char(string='IP address', readonly=True)
    reason = fields.Char(readonly=True)

    # ------------------------------------------------------------------ immutability
    def write(self, vals):
        raise AccessError(_('Login history entries are immutable.'))

    def unlink(self):
        raise AccessError(_('Login history entries cannot be deleted.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Login history is written by the system only.'))
        return super().create(vals_list)

    # ------------------------------------------------------------------ API
    @api.model
    def record(self, company, event, user=None, login=None, device=None, session=None,
               ip=None, reason=None, actor=None):
        outcome = ('failure' if event in FAILURE_EVENTS
                   else 'success' if event in SUCCESS_EVENTS else 'info')
        shown = None
        if login:
            shown = ap.normalize_login(login) or '(invalid format)'
        return self.sudo().create({
            'at': fields.Datetime.now().replace(microsecond=0), 'event': event,
            'outcome': outcome, 'company_id': company.id,
            'user_id': user.id if user else False,
            'login_attempted': (shown or (user.login if user else False)) or False,
            'device_id': device.id if device else False,
            'session_id': session.id if session else False,
            'actor_user_id': actor.id if actor else False,
            'ip': (ip or '')[:64] or False, 'reason': (reason or '')[:250] or False,
        })

    @api.model
    def count_recent(self, company, events, since_seconds, ip=None, user=None):
        """Number of matching events in the last ``since_seconds`` (used for alert rules)."""
        domain = [('company_id', '=', company.id), ('event', 'in', list(events)),
                  ('at', '>=', fields.Datetime.now() - timedelta(seconds=since_seconds))]
        if ip:
            domain.append(('ip', '=', ip))
        if user:
            domain.append(('user_id', '=', user.id))
        return self.sudo().search_count(domain)

    @api.model
    def _cron_purge(self):
        """Retention: keep ``secure_guard_browser.login_log_retention_days`` days (365)."""
        raw = self.env['ir.config_parameter'].sudo().get_param(
            'secure_guard_browser.login_log_retention_days', '365')
        try:
            days = max(30, int(raw))
        except ValueError:
            days = 365
        self.env.cr.execute('DELETE FROM secure_guard_browser_login_log WHERE at < %s',
                            [fields.Datetime.now() - timedelta(days=days)])
