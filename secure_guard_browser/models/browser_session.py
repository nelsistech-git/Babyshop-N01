# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.secure_guard_license.models import crypto

from . import auth_primitives as ap

MANAGER_GROUP = 'secure_guard_browser.group_browser_manager'
ACCESS_TTL = 900            # seconds; matches docs/03-api-specification.md (15 minutes)
STATES = [('active', 'Active'), ('expired', 'Expired'), ('revoked', 'Revoked'),
          ('closed', 'Signed out')]
END_EVENT = {'expired': 'session_expired', 'revoked': 'session_revoked', 'closed': 'logout'}


class SecureGuardBrowserSession(models.Model):
    """One signed-in browser. Tokens are opaque and stored only as keyed hashes.

    * ``access`` token: 15 minutes, sent on every protected call.
    * ``refresh`` token: rotated on every use; presenting an already-rotated one revokes the
      whole session (theft indicator).
    * The session also ends at ``expires_at`` (absolute) or after ``idle_timeout_s`` without
      activity, whichever comes first, and the moment the account, device or licence stops
      being valid. These rules are enforced on every request, so a stale ``state`` value
      (cron not run yet) never lets a dead session through.
    """

    _name = 'secure.guard.browser.session'
    _description = 'Secure Guard Browser Session'
    _order = 'issued_at desc, id desc'

    name = fields.Char(compute='_compute_name')
    user_id = fields.Many2one('secure.guard.browser.user', string='Browser user', required=True,
                              index=True, ondelete='restrict', readonly=True)
    company_id = fields.Many2one('res.company', related='user_id.company_id', store=True,
                                 index=True)
    employee_id = fields.Many2one('hr.employee', related='user_id.employee_id', store=True)
    activation_id = fields.Many2one('secure.guard.license.activation', string='Installation',
                                    required=True, index=True, ondelete='restrict',
                                    readonly=True)
    device_id = fields.Many2one('secure.guard.license.device', related='activation_id.device_id',
                                store=True, index=True, string='Device')
    state = fields.Selection(STATES, default='active', required=True, index=True,
                             readonly=True)
    access_hash = fields.Char(required=True, copy=False, readonly=True, groups='base.group_system')
    refresh_hash = fields.Char(required=True, copy=False, readonly=True, groups='base.group_system')
    prev_refresh_hash = fields.Char(copy=False, readonly=True, groups='base.group_system')
    issued_at = fields.Datetime(required=True, readonly=True)
    last_seen_at = fields.Datetime(required=True, readonly=True)
    access_expires_at = fields.Datetime(required=True, readonly=True)
    expires_at = fields.Datetime(string='Hard expiry', required=True, readonly=True, index=True)
    idle_timeout_s = fields.Integer(required=True, readonly=True)
    idle_expires_at = fields.Datetime(compute='_compute_idle_expires_at')
    refresh_count = fields.Integer(readonly=True, default=0)
    ended_at = fields.Datetime(readonly=True)
    end_reason = fields.Char(readonly=True)
    public_ip = fields.Char(string='IP address', readonly=True)

    _sql_constraints = [
        ('access_hash_uniq', 'unique(access_hash)', 'Duplicate access token.'),
        ('refresh_hash_uniq', 'unique(refresh_hash)', 'Duplicate refresh token.'),
    ]

    @api.depends('user_id.login', 'device_id.name')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s @ %s' % (rec.user_id.login or '?', rec.device_id.name or '?')

    @api.depends('last_seen_at', 'idle_timeout_s')
    def _compute_idle_expires_at(self):
        for rec in self:
            rec.idle_expires_at = (rec.last_seen_at + timedelta(seconds=rec.idle_timeout_s)
                                   if rec.last_seen_at else False)

    # ------------------------------------------------------------------ keys / guards
    @api.model
    def token_key(self):
        """Dedicated sub-key: a licence-HMAC leak elsewhere cannot forge token hashes."""
        return crypto.derive_key(crypto.load_secret('SG_LICENSE_HMAC_KEY'), 'browser-token-hmac')

    def write(self, vals):
        if not self.env.su:
            raise AccessError(_('Sessions change only through their actions.'))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Sessions are created by the sign-in service only.'))
        return super().create(vals_list)

    def _check_manager(self):
        if not (self.env.su or self.env.user.has_group(MANAGER_GROUP)):
            raise AccessError(_('Only browser-user managers can do this.'))

    # ------------------------------------------------------------------ lifecycle
    @api.model
    def open_session(self, user, activation, ip, policy):
        """Create a session and its tokens. -> (session, access_token, refresh_token).

        Before opening, sessions that can no longer be legitimate are closed: anything still
        active on this installation (a different or crashed sign-in) and the oldest sessions of
        the user beyond the concurrent-session limit.
        """
        now = fields.Datetime.now().replace(microsecond=0)
        Session = self.sudo()
        Session.search([('activation_id', '=', activation.id),
                        ('state', '=', 'active')])._end('revoked', 'Superseded by a new sign-in',
                                                        ip=ip)
        mine = Session.search([('user_id', '=', user.id), ('state', '=', 'active')],
                              order='issued_at asc, id asc')
        surplus = len(mine) - (policy.max_concurrent_sessions - 1)
        if surplus > 0:
            mine[:surplus]._end('revoked', 'Superseded: too many concurrent sessions', ip=ip)
        key = self.token_key()
        access = ap.new_token(ap.ACCESS_PREFIX)
        refresh = ap.new_token(ap.REFRESH_PREFIX)
        hard_expiry = now + timedelta(hours=policy.session_max_hours)
        session = Session.create({
            'user_id': user.id, 'activation_id': activation.id, 'state': 'active',
            'access_hash': ap.hash_token(key, access), 'refresh_hash': ap.hash_token(key, refresh),
            'issued_at': now, 'last_seen_at': now,
            'access_expires_at': min(now + timedelta(seconds=ACCESS_TTL), hard_expiry),
            'expires_at': hard_expiry, 'idle_timeout_s': policy.idle_timeout_minutes * 60,
            'public_ip': (ip or '')[:64] or False,
        })
        return session, access, refresh

    def _end(self, state, reason, actor_user=None, ip=None):
        """Close live sessions (idempotent) and log it. ``state``: expired/revoked/closed."""
        Log = self.env['secure.guard.browser.login.log']
        for sess in self.sudo().filtered(lambda s: s.state == 'active'):
            sess.write({'state': state, 'ended_at': fields.Datetime.now(), 'end_reason': reason})
            Log.record(sess.company_id, END_EVENT[state], user=sess.user_id,
                       device=sess.device_id, session=sess, ip=ip, reason=reason,
                       actor=actor_user)

    def invalid_reason(self, now):
        """Why this session may not be used right now, or None when it is fully valid.

        Pure read: the caller closes the session when a reason is returned. The order is
        deliberate - terminal states are reported before an expired access token, so a revoked
        session is never told "refresh and carry on".
        """
        self.ensure_one()
        if self.state != 'active':
            return {'expired': 'expired', 'revoked': 'revoked', 'closed': 'closed'}.get(
                self.state, 'revoked')
        if now >= self.expires_at:
            return 'expired'
        if now >= self.last_seen_at + timedelta(seconds=self.idle_timeout_s):
            return 'idle'
        user = self.user_id.sudo()
        if user.state != 'active' or not user.active:
            return 'blocked'
        if self.activation_id.sudo().state != 'active':
            return 'device_revoked'
        if not user._device_allowed(self.device_id.sudo()):
            return 'device_unassigned'
        return None

    # ------------------------------------------------------------------ administrator actions
    def action_revoke(self):
        self._check_manager()
        self._end('revoked', _('Revoked by administrator'), actor_user=self.env.user)
        return True

    # ------------------------------------------------------------------ cron
    @api.model
    def _cron_expire_sessions(self):
        now = fields.Datetime.now()
        self.env.cr.execute(
            "SELECT id, (expires_at <= %(now)s) AS hard FROM secure_guard_browser_session "
            "WHERE state = 'active' AND (expires_at <= %(now)s OR "
            "last_seen_at + idle_timeout_s * INTERVAL '1 second' <= %(now)s)", {'now': now})
        rows = self.env.cr.fetchall()
        for hard, label in ((True, 'Session reached its maximum length'),
                            (False, 'Signed out after inactivity')):
            ids = [r[0] for r in rows if bool(r[1]) is hard]
            if ids:
                self.sudo().browse(ids)._end('expired', label)
        # Retention: ended sessions are kept 30 days (docs/04-security-architecture.md).
        self.env.cr.execute(
            "DELETE FROM secure_guard_browser_session WHERE state <> 'active' AND ended_at < %s",
            [now - timedelta(days=30)])
