# -*- coding: utf-8 -*-
import json
import time
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from odoo.addons.secure_guard_license.models import crypto

from . import auth_primitives as ap

MANAGER_GROUP = 'secure_guard_browser.group_browser_manager'
STATES = [('draft', 'Not activated'), ('active', 'Active'), ('suspended', 'Suspended'),
          ('disabled', 'Disabled')]
# Written only by code that runs as superuser (the actions below and the sign-in service).
PROTECTED_FIELDS = {
    'state', 'password_hash', 'password_history', 'password_changed_at', 'must_change_password',
    'temp_password_expires', 'failed_attempts', 'last_failed_at', 'locked_until',
    'last_login_at', 'last_login_ip', 'mfa_enabled', 'mfa_secret_enc', 'mfa_last_step',
    'suspended_reason', 'suspended_on', 'disabled_reason',
}


class SecureGuardBrowserUser(models.Model):
    """An account that signs in to the Secure Browser launcher.

    Credentials live only here, in Odoo: the password as a salted hash (argon2id), the MFA
    secret AES-GCM encrypted. The desktop app never holds a password or a permanent secret.
    """

    _name = 'secure.guard.browser.user'
    _description = 'Secure Guard Browser User'
    _inherit = ['mail.thread']
    _order = 'login'

    name = fields.Char(string='Display name', required=True, tracking=True)
    login = fields.Char(string='Browser User ID', required=True, index=True, copy=False,
                        tracking=True)
    company_id = fields.Many2one('res.company', string='Company', required=True, index=True,
                                 default=lambda self: self.env.company, tracking=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', index=True, tracking=True,
                                  ondelete='set null',
                                  domain="[('company_id', '=', company_id)]")
    active = fields.Boolean(default=True)
    state = fields.Selection(STATES, default='draft', required=True, index=True, tracking=True,
                             copy=False, readonly=True)
    device_policy = fields.Selection(
        [('assigned', 'Only devices assigned below'),
         ('company', 'Any device of the company')],
        string='Device access', default='assigned', required=True, tracking=True,
        help='"Only devices assigned below" is the secure default: a user with no assigned '
             'device cannot sign in anywhere.')
    access_ids = fields.One2many('secure.guard.browser.access', 'user_id', string='Devices')
    device_ids = fields.Many2many('secure.guard.license.device', compute='_compute_device_ids',
                                  string='Assigned devices')
    session_ids = fields.One2many('secure.guard.browser.session', 'user_id', readonly=True)
    log_ids = fields.One2many('secure.guard.browser.login.log', 'user_id', readonly=True)
    alert_ids = fields.One2many('secure.guard.browser.alert', 'user_id', readonly=True)
    device_count = fields.Integer(compute='_compute_counts')
    session_count = fields.Integer(compute='_compute_counts', string='Active sessions')
    alert_count = fields.Integer(compute='_compute_counts', string='Open alerts')

    # --- credentials (never shown in any view, never returned by any API)
    password_hash = fields.Char(readonly=True, copy=False, prefetch=False,
                                groups='base.group_system')
    password_history = fields.Text(readonly=True, copy=False, prefetch=False,
                                   groups='base.group_system')
    password_changed_at = fields.Datetime(readonly=True, copy=False)
    must_change_password = fields.Boolean(readonly=True, copy=False, tracking=True)
    temp_password_expires = fields.Datetime(readonly=True, copy=False)
    has_password = fields.Boolean(compute='_compute_has_password')
    # --- lockout
    failed_attempts = fields.Integer(readonly=True, copy=False)
    last_failed_at = fields.Datetime(readonly=True, copy=False)
    locked_until = fields.Datetime(readonly=True, copy=False)
    is_locked = fields.Boolean(compute='_compute_is_locked')
    last_login_at = fields.Datetime(readonly=True, copy=False)
    last_login_ip = fields.Char(readonly=True, copy=False)
    # --- MFA (optional, per user)
    mfa_enabled = fields.Boolean(string='MFA enabled', readonly=True, copy=False, tracking=True)
    mfa_secret_enc = fields.Text(readonly=True, copy=False, prefetch=False,
                                 groups='base.group_system')
    mfa_last_step = fields.Integer(readonly=True, copy=False, default=0,
                                   groups='base.group_system')
    # --- reasons
    suspended_reason = fields.Text(readonly=True, copy=False)
    suspended_on = fields.Datetime(readonly=True, copy=False)
    disabled_reason = fields.Text(readonly=True, copy=False)

    _sql_constraints = [
        ('company_login_uniq', 'unique(company_id, login)',
         'This Browser User ID is already used in this company.'),
    ]

    # ------------------------------------------------------------------ computes
    @api.depends('name', 'login')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = '%s (%s)' % (rec.name or '', rec.login or '') if rec.login \
                else (rec.name or '')

    @api.depends('access_ids.device_id')
    def _compute_device_ids(self):
        for rec in self:
            rec.device_ids = rec.access_ids.device_id

    def _compute_counts(self):
        for rec in self:
            if not rec.id:                      # unsaved record in a form view
                rec.device_count = rec.session_count = rec.alert_count = 0
                continue
            rec.device_count = len(rec.access_ids)
            rec.session_count = self.env['secure.guard.browser.session'].sudo().search_count(
                [('user_id', '=', rec.id), ('state', '=', 'active')])
            rec.alert_count = self.env['secure.guard.browser.alert'].sudo().search_count(
                [('user_id', '=', rec.id), ('state', '!=', 'resolved')])

    def _compute_has_password(self):
        for rec in self:
            rec.has_password = bool(rec.sudo().password_hash)

    def _compute_is_locked(self):
        now = fields.Datetime.now()
        for rec in self:
            rec.is_locked = bool(rec.locked_until and rec.locked_until > now)

    # ------------------------------------------------------------------ constraints
    @api.constrains('login')
    def _check_login(self):
        for rec in self:
            if ap.normalize_login(rec.login) != rec.login:
                raise ValidationError(_(
                    'The Browser User ID must be 3-64 characters: lower-case letters, digits, '
                    'dots, hyphens, underscores or @, starting and ending with a letter or '
                    'digit.'))

    @api.constrains('employee_id', 'company_id')
    def _check_employee(self):
        for rec in self:
            emp = rec.employee_id
            if not emp:
                continue
            if emp.sudo().company_id != rec.company_id:
                raise ValidationError(_('The employee belongs to a different company.'))
            if self.sudo().search_count([('employee_id', '=', emp.id), ('id', '!=', rec.id),
                                         ('company_id', '=', rec.company_id.id)]):
                raise ValidationError(_('%s already has a browser user account.', emp.name))

    # ------------------------------------------------------------------ guards
    def _check_manager(self):
        if self.env.su:
            return
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_('Only browser-user managers can do this.'))
        if self:
            # Several actions write through sudo(); without this, a manager of company A could
            # run them on the account of company B by id (RPC does not apply record rules to
            # browse()). Enforce write access and the company record rule up front.
            self.check_access_rights('write')
            self.check_access_rule('write')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self._check_manager()
        for vals in vals_list:
            if not self.env.su and PROTECTED_FIELDS & set(vals):
                raise AccessError(_('Account state and credentials change only through the '
                                    'account actions.'))
            if vals.get('login'):
                vals['login'] = ap.normalize_login(vals['login']) or vals['login']
            if not vals.get('name') and vals.get('employee_id'):
                vals['name'] = self.env['hr.employee'].sudo().browse(vals['employee_id']).name
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if PROTECTED_FIELDS & set(vals):
                raise AccessError(_('Account state and credentials change only through the '
                                    'account actions.'))
        if 'login' in vals:
            vals = dict(vals, login=ap.normalize_login(vals['login']) or vals['login'])
            if any(rec.state != 'draft' and rec.login != vals['login'] for rec in self):
                raise UserError(_('The Browser User ID cannot change after activation: '
                                  'it is recorded in the history and remembered by devices.'))
        if 'company_id' in vals:
            for rec in self:
                if rec.company_id.id != vals['company_id'] and (
                        rec.access_ids or rec.sudo().session_ids or rec.sudo().log_ids):
                    raise UserError(_('The company cannot change once the user has device '
                                      'access or history.'))
        return super().write(vals)

    def unlink(self):
        self._check_manager()
        for rec in self:
            if rec.state != 'draft' or rec.sudo().log_ids or rec.sudo().session_ids:
                raise UserError(_('Only users that were never activated can be deleted. '
                                  'Disable the user instead; the history is kept.'))
        return super().unlink()

    # ------------------------------------------------------------------ helpers
    def _policy(self):
        self.ensure_one()
        return self.env['secure.guard.browser.policy'].for_company(self.company_id)

    def _log(self, event, reason=None, device=None, actor=None, ip=None):
        """Append to the login history. Administrator actions record who did it."""
        self.ensure_one()
        if actor is None and not self.env.su:
            actor = self.env.user
        return self.env['secure.guard.browser.login.log'].record(
            self.company_id, event, user=self, reason=reason, device=device, ip=ip, actor=actor)

    def _device_allowed(self, device):
        """May this user sign in from this licensed device? (policy + explicit grants)"""
        self.ensure_one()
        device = device.sudo()
        if not device or device.company_id != self.company_id:
            return False
        if self.device_policy == 'company':
            return True
        return bool(self.sudo().access_ids.filtered(lambda a: a.device_id == device))

    def _revoke_sessions(self, reason, actor=None, ip=None):
        """End every live session of this user. -> number of sessions ended."""
        live = self.sudo().session_ids.filtered(lambda s: s.state == 'active')
        live._end('revoked', reason, actor_user=actor, ip=ip)
        return len(live)

    # --- password material (sudo only)
    def _history_hashes(self):
        self.ensure_one()
        try:
            data = json.loads(self.sudo().password_history or '[]')
        except ValueError:
            return []
        return [h for h in data if isinstance(h, str)]

    def _push_history(self, old_hash, policy):
        """Value for ``password_history`` after retiring ``old_hash``."""
        hashes = self._history_hashes()
        if old_hash and policy.history_count:
            hashes.append(old_hash)
        return json.dumps(hashes[-policy.history_count:] if policy.history_count else [])

    def _password_reused(self, password, policy):
        """True when ``password`` equals the current or a remembered previous password."""
        self.ensure_one()
        hashes = []
        if self.sudo().password_hash:
            hashes.append(self.sudo().password_hash)          # the current one: always barred
        if policy.history_count:
            hashes += self._history_hashes()[-policy.history_count:]
        return any(ap.verify_password(h, password) for h in hashes)

    def _set_password(self, password, policy, temporary=False, event=None):
        """Store a new password hash (+ history), clear lockout, end sessions.

        ``temporary`` marks it as an initial/reset password the user must replace.
        """
        self.ensure_one()
        user = self.sudo()
        now = fields.Datetime.now().replace(microsecond=0)
        vals = {
            'password_hash': ap.hash_password(password),
            'password_history': self._push_history(user.password_hash, policy),
            'password_changed_at': now, 'must_change_password': temporary,
            'temp_password_expires': now + timedelta(hours=policy.temp_password_hours)
            if temporary else False,
            'failed_attempts': 0, 'last_failed_at': False, 'locked_until': False,
        }
        user.write(vals)

    def _issue_temp_password(self):
        self.ensure_one()
        policy = self._policy()
        password = ap.generate_temp_password(policy.temp_password_length, True)
        self._set_password(password, policy, temporary=True)
        return password

    def _credential_action(self, kind, secret, extra=None):
        self.ensure_one()
        wiz = self.env['secure.guard.browser.credential.wizard'].create({
            'user_id': self.id, 'kind': kind, 'secret_text': secret,
            'extra_text': extra or False,
        })
        titles = {'temp_password': _('Temporary password'), 'mfa': _('Set up MFA')}
        return {'type': 'ir.actions.act_window', 'res_model': wiz._name, 'res_id': wiz.id,
                'view_mode': 'form', 'target': 'new', 'name': titles[kind]}

    # --- MFA (sudo only)
    def _mfa_aad(self):
        self.ensure_one()
        return ('sg-browser-mfa:%d' % self.id).encode()

    def _mfa_key(self):
        return crypto.derive_key(crypto.load_secret('SG_FIELD_ENCRYPTION_KEY'),
                                 'field-encryption')

    def _mfa_secret(self):
        """Decrypted TOTP secret (base32). Raises KeyConfigError when the key is wrong."""
        self.ensure_one()
        blob = self.sudo().mfa_secret_enc
        if not blob:
            return None
        return crypto.unseal(self._mfa_key(), blob, self._mfa_aad()).decode('ascii')

    def _mfa_check(self, code, now_ts=None):
        """Validate a TOTP code and burn its time step. -> True / False.

        The step is recorded with a conditional UPDATE, so two concurrent requests presenting
        the same code cannot both succeed.
        """
        self.ensure_one()
        secret = self._mfa_secret()
        if not secret:
            return False
        step = ap.verify_totp(secret, code, now_ts or time.time(),
                              last_step=self.sudo().mfa_last_step or 0)
        if step is None:
            return False
        self.env.cr.execute(
            'UPDATE secure_guard_browser_user SET mfa_last_step = %s WHERE id = %s AND '
            'COALESCE(mfa_last_step, 0) < %s RETURNING id', [step, self.id, step])
        won = bool(self.env.cr.fetchone())
        self.invalidate_recordset(['mfa_last_step'])
        return won

    # ------------------------------------------------------------------ manager actions
    def action_activate(self):
        """Activate the account. A new account also gets its one-time temporary password."""
        self._check_manager()
        self.ensure_one()
        if self.state not in ('draft', 'disabled'):
            raise UserError(_('Only accounts that are not activated or disabled can be '
                              'activated.'))
        issue = not self.sudo().password_hash
        password = self._issue_temp_password() if issue else None
        self.sudo().write({'state': 'active', 'disabled_reason': False})
        self._log('user_activated', reason=_('Temporary password issued') if issue else None)
        if issue:
            self._log('password_reset', reason=_('Initial temporary password'))
            return self._credential_action('temp_password', password)
        return True

    def action_reset_password(self):
        """New one-time password; ends sessions, clears any lockout, forces a change."""
        self._check_manager()
        self.ensure_one()
        if self.state == 'draft':
            raise UserError(_('Activate the account first: that issues the first password.'))
        password = self._issue_temp_password()
        ended = self._revoke_sessions('Password reset by administrator', actor=self.env.user)
        self._log('password_reset', reason=_('%d session(s) ended', ended))
        self.message_post(body=_('A new temporary password was issued. The user must change it '
                                 'at the next sign-in.'))
        return self._credential_action('temp_password', password)

    def action_suspend(self, reason=None):
        self._check_manager()
        for rec in self:
            if rec.state != 'active':
                raise UserError(_('Only active accounts can be suspended.'))
            rec.sudo().write({'state': 'suspended', 'suspended_reason': reason or False,
                              'suspended_on': fields.Datetime.now()})
            ended = rec._revoke_sessions('Account suspended', actor=self.env.user)
            rec._log('user_suspended', reason=reason)
            rec.message_post(body=_('Suspended: %(reason)s (%(n)d session(s) ended)',
                                    reason=reason or '-', n=ended))
        return True

    def action_resume(self):
        self._check_manager()
        for rec in self:
            if rec.state != 'suspended':
                raise UserError(_('Only suspended accounts can be resumed.'))
            rec.sudo().write({'state': 'active', 'suspended_reason': False,
                              'suspended_on': False, 'failed_attempts': 0,
                              'last_failed_at': False, 'locked_until': False})
            rec._log('user_resumed')
        return True

    def action_disable(self, reason=None):
        self._check_manager()
        for rec in self:
            if rec.state not in ('active', 'suspended'):
                raise UserError(_('Only active or suspended accounts can be disabled.'))
            rec.sudo().write({'state': 'disabled', 'disabled_reason': reason or False,
                              'suspended_reason': False, 'suspended_on': False})
            rec._revoke_sessions('Account disabled', actor=self.env.user)
            rec._log('user_disabled', reason=reason)
        return True

    def action_unlock(self):
        self._check_manager()
        for rec in self:
            rec.sudo().write({'failed_attempts': 0, 'last_failed_at': False,
                              'locked_until': False})
            rec._log('account_unlocked')
        return True

    def action_revoke_sessions(self, reason=None):
        self._check_manager()
        total = 0
        for rec in self:
            total += rec._revoke_sessions(reason or _('Revoked by administrator'),
                                         actor=self.env.user)
        return total

    def action_setup_mfa(self):
        self._check_manager()
        self.ensure_one()
        if self.mfa_enabled:
            raise UserError(_('MFA is already enabled. Disable it first to set it up again.'))
        if self.state == 'draft':
            raise UserError(_('Activate the account first.'))
        try:
            secret = ap.new_totp_secret()
            blob = crypto.seal(self._mfa_key(), secret.encode('ascii'), self._mfa_aad())
        except crypto.KeyConfigError as exc:
            raise UserError(_('Server secret problem: %s. Ask your system administrator to '
                              'set SG_FIELD_ENCRYPTION_KEY.') % exc) from exc
        self.sudo().write({'mfa_secret_enc': blob, 'mfa_enabled': True, 'mfa_last_step': 0})
        self._log('mfa_enabled')
        account = '%s@%s' % (self.login, self.company_id.sg_tenant_slug or self.company_id.name)
        return self._credential_action('mfa', secret, extra=ap.provisioning_uri(secret, account))

    def action_disable_mfa(self):
        self._check_manager()
        for rec in self:
            if rec.mfa_enabled:
                rec.sudo().write({'mfa_enabled': False, 'mfa_secret_enc': False,
                                  'mfa_last_step': 0})
                rec._log('mfa_disabled')
        return True

    def action_open_reason_wizard(self):
        self.ensure_one()
        action = self.env.context.get('sg_reason_action')
        if action not in ('suspend', 'disable', 'revoke_sessions'):
            raise UserError(_('Unknown action.'))
        wiz = self.env['secure.guard.browser.reason.wizard'].create(
            {'user_id': self.id, 'action': action})
        return {'type': 'ir.actions.act_window', 'res_model': wiz._name, 'res_id': wiz.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Reason')}

    # --- smart buttons
    def _open(self, model, name, domain_field='user_id'):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
                'view_mode': 'tree,form', 'domain': [(domain_field, '=', self.id)],
                'context': {'default_user_id': self.id}}

    def action_open_access(self):
        self.ensure_one()
        act = self._open('secure.guard.browser.access', _('Device access'))
        act['view_mode'] = 'tree'
        return act

    def action_open_sessions(self):
        return self._open('secure.guard.browser.session', _('Sessions'))

    def action_open_logs(self):
        return self._open('secure.guard.browser.login.log', _('Login history'))

    def action_open_alerts(self):
        return self._open('secure.guard.browser.alert', _('Security alerts'))
