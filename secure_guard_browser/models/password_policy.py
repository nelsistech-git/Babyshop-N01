# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

MANAGER_GROUP = 'secure_guard_browser.group_browser_manager'


class SecureGuardBrowserPolicy(models.Model):
    """Password, lockout, session and alert rules for one company (tenant).

    One row per company. ``for_company`` creates the defaults on first use, so the API never
    has to cope with a missing policy.
    """

    _name = 'secure.guard.browser.policy'
    _description = 'Secure Guard Browser Security Policy'
    _inherit = ['mail.thread']
    _order = 'company_id'

    name = fields.Char(compute='_compute_name')
    company_id = fields.Many2one('res.company', required=True, index=True, tracking=True,
                                 default=lambda self: self.env.company, ondelete='cascade')
    # --- password rules
    min_length = fields.Integer(string='Minimum length', default=12, tracking=True)
    require_upper = fields.Boolean(string='Upper-case letter', default=True, tracking=True)
    require_lower = fields.Boolean(string='Lower-case letter', default=True, tracking=True)
    require_digit = fields.Boolean(string='Digit', default=True, tracking=True)
    require_symbol = fields.Boolean(string='Symbol', default=False, tracking=True)
    history_count = fields.Integer(
        string='Passwords remembered', default=5, tracking=True,
        help='A new password may not repeat any of this many previous ones. 0 disables.')
    max_age_days = fields.Integer(
        string='Password lifetime (days)', default=180, tracking=True,
        help='After this many days the user must choose a new password. 0 = never expires.')
    temp_password_length = fields.Integer(string='Temporary password length', default=16)
    temp_password_hours = fields.Integer(
        string='Temporary password valid for (hours)', default=48,
        help='An unused temporary password stops working after this time; an administrator '
             'must issue a new one.')
    # --- lockout
    max_failed_attempts = fields.Integer(string='Failed attempts before lockout', default=5,
                                         tracking=True)
    failure_window_minutes = fields.Integer(
        string='Failure counting window (minutes)', default=15,
        help='Failed attempts older than this are forgotten.')
    lockout_minutes = fields.Integer(string='Lockout duration (minutes)', default=15,
                                     tracking=True)
    # --- sessions
    idle_timeout_minutes = fields.Integer(string='Inactivity timeout (minutes)', default=30,
                                          tracking=True)
    session_max_hours = fields.Integer(string='Maximum session length (hours)', default=12,
                                       tracking=True)
    max_concurrent_sessions = fields.Integer(string='Concurrent sessions per user', default=2,
                                             tracking=True)
    # --- alerts
    alert_after_failures = fields.Integer(
        string='Alert after this many failures', default=3,
        help='A "failed logins" alert is raised for an account when this many consecutive '
             'failures happen. The lockout alert is always raised.')
    alert_ip_threshold = fields.Integer(
        string='Alert after failures from one IP', default=10,
        help='Failures (any account, including unknown IDs) from one address inside the '
             'counting window that raise a password-spraying alert.')
    notify_managers = fields.Boolean(string='Notify managers', default=True,
                                     help='Send alerts to browser-user managers through Odoo '
                                          'notifications (inbox or e-mail per their preference).')

    _sql_constraints = [
        ('company_uniq', 'unique(company_id)', 'There is already a policy for this company.'),
    ]

    @api.depends('company_id')
    def _compute_name(self):
        for rec in self:
            rec.name = _('Security policy - %s') % (rec.company_id.name or '')

    @api.constrains('min_length', 'history_count', 'max_age_days', 'temp_password_length',
                    'temp_password_hours', 'max_failed_attempts', 'failure_window_minutes',
                    'lockout_minutes', 'idle_timeout_minutes', 'session_max_hours',
                    'max_concurrent_sessions', 'alert_after_failures', 'alert_ip_threshold')
    def _check_ranges(self):
        rules = {
            'min_length': (8, 128), 'history_count': (0, 24), 'max_age_days': (0, 3650),
            'temp_password_length': (12, 64), 'temp_password_hours': (1, 720),
            'max_failed_attempts': (3, 20), 'failure_window_minutes': (1, 1440),
            'lockout_minutes': (1, 1440), 'idle_timeout_minutes': (1, 1440),
            'session_max_hours': (1, 168), 'max_concurrent_sessions': (1, 10),
            'alert_after_failures': (1, 20), 'alert_ip_threshold': (3, 1000),
        }
        for rec in self:
            for fname, (low, high) in rules.items():
                if not low <= rec[fname] <= high:
                    raise ValidationError(_('%(field)s must be between %(low)s and %(high)s.',
                                            field=rec._fields[fname].string, low=low, high=high))
            if rec.temp_password_length < rec.min_length:
                raise ValidationError(_('The temporary password must be at least as long as '
                                        'the minimum password length.'))

    # ------------------------------------------------------------------ access
    @api.model
    def for_company(self, company):
        """The policy of ``company``; created with defaults when it does not exist yet."""
        policy = self.sudo().with_context(active_test=False).search(
            [('company_id', '=', company.id)], limit=1)
        if not policy:
            policy = self.sudo().with_context(tracking_disable=True).create(
                {'company_id': company.id})
        return policy

    def rules_for_client(self):
        """What the launcher may show as hints on the change-password screen."""
        self.ensure_one()
        return {'min_length': self.min_length, 'require_upper': self.require_upper,
                'require_lower': self.require_lower, 'require_digit': self.require_digit,
                'require_symbol': self.require_symbol}

    def validate(self, password, forbid=()):
        self.ensure_one()
        from . import auth_primitives as ap
        return ap.validate_password(
            password, min_length=self.min_length, require_upper=self.require_upper,
            require_lower=self.require_lower, require_digit=self.require_digit,
            require_symbol=self.require_symbol, forbid=forbid)

    def unlink(self):
        if not (self.env.su or self.env.user.has_group(MANAGER_GROUP)):
            raise AccessError(_('Only browser-user managers can do this.'))
        return super().unlink()
