# -*- coding: utf-8 -*-
import uuid
from datetime import datetime, time, timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import crypto
from .license_plan import LICENSE_TYPES

STATES = [
    ('draft', 'Not started'),
    ('active', 'Active'),
    ('suspended', 'Suspended'),
    ('expired', 'Expired'),
    ('revoked', 'Revoked'),
]
MANAGER_GROUP = 'secure_guard_license.group_license_manager'


def utc_today():
    return datetime.utcnow().date()


class SecureGuardLicense(models.Model):
    _name = 'secure.guard.license'
    _description = 'Secure Guard Licence'
    _inherit = ['mail.thread']
    _order = 'id desc'

    # ------------------------------------------------------------------ fields
    name = fields.Char(string='Licence', readonly=True, copy=False, index=True,
                       help='Masked serial: only the first and last group are kept readable.')
    label = fields.Char(string='Description', tracking=True,
                        help='Free text, e.g. "Dhaka head office".')
    public_id = fields.Char(string='Licence ID', readonly=True, copy=False, index=True,
                            default=lambda self: uuid.uuid4().hex,
                            help='Non-secret identifier used by the admin API.')
    company_id = fields.Many2one('res.company', string='Company', required=True, index=True,
                                 default=lambda self: self.env.company, tracking=True)
    plan_id = fields.Many2one('secure.guard.license.plan', string='Plan', tracking=True)
    license_type = fields.Selection(LICENSE_TYPES, required=True, tracking=True)
    state = fields.Selection(STATES, default='draft', required=True, index=True, tracking=True,
                             copy=False)

    # Serial: only a keyed hash is stored. The plaintext exists once, in memory.
    serial_hash = fields.Char(readonly=True, copy=False, index=True, groups='base.group_system')
    serial_prefix = fields.Char(readonly=True, copy=False, size=4)
    serial_last4 = fields.Char(readonly=True, copy=False, size=4)
    serial_generation = fields.Integer(readonly=True, copy=False, default=0)
    serial_issued_on = fields.Datetime(readonly=True, copy=False)

    starts_on = fields.Date(tracking=True, copy=False)
    expires_on = fields.Date(string='Last valid day', tracking=True, copy=False)
    duration_days = fields.Integer(required=True, default=365)
    max_devices = fields.Integer(string='Device limit', required=True, default=5, tracking=True)
    max_browser = fields.Integer(string='Browser limit', required=True, default=5, tracking=True)
    max_agent = fields.Integer(string='Agent limit', required=True, default=5, tracking=True)
    offline_grace_days = fields.Integer(required=True, default=7, tracking=True)

    suspended_reason = fields.Text(readonly=True, copy=False)
    revoked_reason = fields.Text(readonly=True, copy=False)
    revoked_on = fields.Datetime(readonly=True, copy=False)

    activation_ids = fields.One2many('secure.guard.license.activation', 'license_id',
                                     readonly=True)
    device_ids = fields.One2many('secure.guard.license.device', 'license_id', readonly=True)
    log_ids = fields.One2many('secure.guard.license.log', 'license_id', readonly=True)

    used_devices = fields.Integer(compute='_compute_usage', string='Devices in use')
    used_browser = fields.Integer(compute='_compute_usage', string='Browsers in use')
    used_agent = fields.Integer(compute='_compute_usage', string='Agents in use')
    activation_count = fields.Integer(compute='_compute_usage', string='Activations (all time)')
    days_remaining = fields.Integer(compute='_compute_days_remaining')

    _sql_constraints = [
        ('serial_hash_uniq', 'unique(serial_hash)', 'Serial collision: generate again.'),
        ('public_id_uniq', 'unique(public_id)', 'Duplicate licence identifier.'),
    ]

    # ------------------------------------------------------------------ computes
    @api.depends('activation_ids.state', 'activation_ids.product', 'activation_ids.device_id')
    def _compute_usage(self):
        for lic in self:
            active = lic.activation_ids.filtered(lambda a: a.state == 'active')
            lic.used_devices = len(active.device_id)
            lic.used_browser = len(active.filtered(lambda a: a.product == 'browser'))
            lic.used_agent = len(active.filtered(lambda a: a.product == 'agent'))
            lic.activation_count = len(lic.activation_ids)

    @api.depends('expires_on', 'state')
    def _compute_days_remaining(self):
        today = utc_today()
        for lic in self:
            if lic.expires_on and lic.state in ('active', 'suspended'):
                lic.days_remaining = (lic.expires_on - today).days + 1
            else:
                lic.days_remaining = 0

    # ------------------------------------------------------------------ constraints
    @api.constrains('starts_on', 'expires_on')
    def _check_dates(self):
        for lic in self:
            if lic.starts_on and lic.expires_on and lic.expires_on < lic.starts_on:
                raise ValidationError(_('The last valid day cannot be before the start date.'))

    @api.constrains('duration_days', 'max_devices', 'max_browser', 'max_agent',
                    'offline_grace_days')
    def _check_limits(self):
        for lic in self:
            if not 1 <= lic.duration_days <= 3660:
                raise ValidationError(_('Duration must be between 1 and 3660 days.'))
            if min(lic.max_devices, lic.max_browser, lic.max_agent) < 0 or lic.max_devices < 1:
                raise ValidationError(_('Limits must be positive (browser/agent may be 0).'))
            if not 0 <= lic.offline_grace_days <= 90:
                raise ValidationError(_('Offline grace must be between 0 and 90 days.'))

    @api.onchange('plan_id')
    def _onchange_plan_id(self):
        if self.plan_id:
            for key, value in self.plan_id._license_defaults().items():
                self[key] = value

    # ------------------------------------------------------------------ guards
    def _check_manager(self):
        if self.env.su:
            return
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_('Only licence managers can do this.'))
        if self:
            self.check_access_rights('write')
            self.check_access_rule('write')       # actions write through sudo(): enforce the tenant rule first

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('sg_license_issue'):
            raise UserError(_('Licences are created with "Generate License" so that a serial '
                              'is issued with them.'))
        return super().create(vals_list)

    def write(self, vals):
        forbidden = {'serial_hash', 'serial_prefix', 'serial_last4', 'public_id', 'state'} & set(vals)
        if forbidden and not self.env.su:
            raise AccessError(_('These fields change only through licence actions.'))
        return super().write(vals)

    def unlink(self):
        for lic in self:
            if lic.state != 'draft' or lic.activation_ids:
                raise UserError(_('Only licences that were never used can be deleted. '
                                  'Revoke the licence instead.'))
        return super().unlink()

    # ------------------------------------------------------------------ logging
    def _log(self, event, actor_type=None, **kw):
        """Append to the event log. Actor is inferred when not given: the admin API passes
        ``sg_actor_user`` in the context, cron/system jobs run as OdooBot, everything else
        is the logged-in user."""
        self.ensure_one()
        if actor_type is None:
            api_user = self.env.context.get('sg_actor_user')
            if api_user:
                actor_type, kw['actor_user'] = 'api', self.env['res.users'].browse(api_user)
            elif self.env.uid == SUPERUSER_ID:
                actor_type = 'system'
            else:
                actor_type, kw['actor_user'] = 'user', self.env.user
        return self.env['secure.guard.license.log'].record(self, event, actor_type=actor_type, **kw)

    # ------------------------------------------------------------------ serial issuing
    @api.model
    def generate(self, vals_list):
        """Create licences and issue a serial for each.

        Returns ``[(licence, plaintext_serial), ...]``. The plaintext exists only in the
        returned value: it is neither stored, logged nor recoverable afterwards.
        """
        if not (self.env.su or self.env.user.has_group(MANAGER_GROUP)):
            raise AccessError(_('Only licence managers can generate licences.'))
        prepared = []
        for vals in vals_list:
            vals = dict(vals)
            for forbidden in ('serial_hash', 'serial_prefix', 'serial_last4', 'public_id', 'state'):
                vals.pop(forbidden, None)
            # The records are created with sudo() below, which skips the company record rule, so
            # the tenant is enforced here: a manager can only issue licences for a company they
            # belong to (never for another tenant by passing its company_id).
            company_id = vals.get('company_id') or self.env.company.id
            if not self.env.su and company_id not in self.env.user.company_ids.ids:
                raise AccessError(_('You can only generate licences for your own companies.'))
            vals['company_id'] = company_id
            plan = self.env['secure.guard.license.plan'].browse(vals.get('plan_id'))
            if plan:
                if plan.company_id and plan.company_id.id != company_id:
                    raise AccessError(_('That plan belongs to another company.'))
                for key, value in plan._license_defaults().items():
                    vals.setdefault(key, value)
            if not vals.get('license_type'):
                raise UserError(_('Choose a plan or a licence type.'))
            prepared.append(vals)
        records = self.with_context(sg_license_issue=True).sudo().create(prepared)
        out = []
        for record in records:
            out.append((record, record._issue_serial(event='generated')))
        return out

    def _issue_serial(self, event='generated'):
        self.ensure_one()
        hmac_key = crypto.derive_key(crypto.load_secret('SG_LICENSE_HMAC_KEY'), 'license-hmac')
        for _attempt in range(8):
            serial = crypto.generate_serial()
            digest = crypto.hash_serial(hmac_key, serial)
            # Uniqueness is checked here and, as a backstop, by the SQL constraint.
            if not self.sudo().with_context(active_test=False).search_count(
                    [('serial_hash', '=', digest)]):
                break
        else:  # pragma: no cover - 160-bit space, practically unreachable
            raise UserError(_('Could not generate a unique serial. Try again.'))
        masked = crypto.mask_serial(serial)
        self.sudo().write({
            'serial_hash': digest, 'serial_prefix': serial[:4], 'serial_last4': serial[-4:],
            'name': masked, 'serial_generation': self.serial_generation + 1,
            'serial_issued_on': fields.Datetime.now(),
        })
        self._log(event, note=_('Serial generation %d (%s)') % (self.serial_generation, masked))
        return serial

    def action_reissue_serial(self):
        """Invalidate the old serial and issue a new one (for a leaked key).

        Installed devices keep working (they authenticate with their device key, not
        the serial); only *new* activations need the new serial. Returns the plaintext
        through a one-time wizard record.
        """
        self._check_manager()
        self.ensure_one()
        if self.state == 'revoked':
            raise UserError(_('A revoked licence cannot be re-issued.'))
        serial = self._issue_serial(event='reissued')
        wizard = self.env['secure.guard.license.generate.wizard'].create({
            'state': 'done', 'company_id': self.company_id.id, 'serials_text': serial,
            'license_ids': [(6, 0, self.ids)],
        })
        return wizard._reopen()

    # ------------------------------------------------------------------ state machine
    def _sync_expiry(self):
        """Lazily mark an overdue active licence as expired (the cron does the same nightly)."""
        today = utc_today()
        for lic in self:
            if lic.state == 'active' and lic.expires_on and lic.expires_on < today:
                lic.sudo().write({'state': 'expired'})
                lic._log('expired', actor_type='system', note=_('Term ended %s') % lic.expires_on)

    def _start_term(self, start=None):
        self.ensure_one()
        start = start or utc_today()
        vals = {'state': 'active', 'starts_on': start}
        if not self.expires_on or self.expires_on < start:
            vals['expires_on'] = start + timedelta(days=self.duration_days - 1)
        self.sudo().write(vals)

    def action_activate(self):
        self._check_manager()
        for lic in self:
            if lic.state != 'draft':
                raise UserError(_('Only a licence that has not started can be activated.'))
            lic._start_term()
            lic._log('activated', note=_('Term %s to %s') % (lic.starts_on, lic.expires_on))
        return True

    def action_suspend(self, reason=None):
        self._check_manager()
        for lic in self:
            if lic.state != 'active':
                raise UserError(_('Only an active licence can be suspended.'))
            lic.sudo().write({'state': 'suspended', 'suspended_reason': reason or False})
            lic._log('suspended', note=reason)
        return True

    def action_resume(self):
        self._check_manager()
        for lic in self:
            if lic.state != 'suspended':
                raise UserError(_('Only a suspended licence can be resumed.'))
            overdue = lic.expires_on and lic.expires_on < utc_today()
            lic.sudo().write({'state': 'expired' if overdue else 'active',
                              'suspended_reason': False})
            lic._log('resumed', note=_('Licence is now %s') % ('expired' if overdue else 'active'))
        return True

    def action_revoke(self, reason=None):
        """Permanent. Closes every activation; installed clients learn on their next lease
        refresh and stop signing in. Idempotent."""
        self._check_manager()
        for lic in self:
            if lic.state == 'revoked':
                continue
            lic.sudo().write({'state': 'revoked', 'revoked_reason': reason or False,
                              'revoked_on': fields.Datetime.now()})
            lic.activation_ids._end('revoked', reason or _('Licence revoked'),
                                    actor_type='system', event='revoked')
            lic._log('revoked', note=reason)
        return True

    def action_renew(self, days=None):
        """Extend the term by ``days`` (default: the licence duration), counted from the
        later of the current last valid day and today. Re-opens an expired licence."""
        self._check_manager()
        days = int(days or 0)
        for lic in self:
            if lic.state in ('draft', 'revoked'):
                raise UserError(_('A licence that has not started or is revoked cannot be renewed.'))
            step = days or lic.duration_days
            if not 1 <= step <= 3660:
                raise UserError(_('Renewal must be between 1 and 3660 days.'))
            today = utc_today()
            old = lic.expires_on
            new = max(old or today, today) + timedelta(days=step)
            vals = {'expires_on': new}
            if lic.state == 'expired':
                vals['state'] = 'active'
            lic.sudo().write(vals)
            lic._log('renewed', note=_('Extended by %d days to %s') % (step, new),
                     details={'old_expiry': str(old), 'new_expiry': str(new), 'days': step})
        return True

    @api.model
    def _cron_expire_licenses(self):
        due = self.sudo().search([('state', '=', 'active'), ('expires_on', '<', utc_today())])
        due._sync_expiry()
        return len(due)

    # ------------------------------------------------------------------ lease timing
    def _valid_until(self):
        self.ensure_one()
        return datetime.combine(self.expires_on, time(23, 59, 59))

    def _grace_until(self):
        return self._valid_until() + timedelta(days=self.offline_grace_days)

    # ------------------------------------------------------------------ UI helpers
    def action_verify_log_chain(self):
        self.ensure_one()
        ok, bad = self.env['secure.guard.license.log']._verify_chain_for(self)
        if ok:
            msg, kind = _('The event log is intact.'), 'success'
        else:
            msg, kind = _('The event log was altered. First bad entry: #%d.') % bad, 'danger'
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('Log integrity'), 'message': msg, 'type': kind,
                           'sticky': not ok}}

    def _open_related(self, model, name, domain):
        return {'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
                'view_mode': 'tree,form', 'domain': domain,
                'context': {'default_license_id': self.id}}

    def action_open_activations(self):
        self.ensure_one()
        return self._open_related('secure.guard.license.activation', _('Activations'),
                                  [('license_id', '=', self.id)])

    def action_open_devices(self):
        self.ensure_one()
        return self._open_related('secure.guard.license.device', _('Devices'),
                                  [('license_id', '=', self.id)])

    def action_open_logs(self):
        self.ensure_one()
        return self._open_related('secure.guard.license.log', _('Event log'),
                                  [('license_id', '=', self.id)])

    def action_open_renew_wizard(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'secure.guard.license.renew.wizard',
                'view_mode': 'form', 'target': 'new',
                'context': {'default_license_id': self.id}}

    def action_open_reason_wizard(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'secure.guard.license.reason.wizard',
                'view_mode': 'form', 'target': 'new',
                'context': {'default_license_id': self.id,
                            'default_action': self.env.context.get('sg_reason_action', 'suspend')}}
