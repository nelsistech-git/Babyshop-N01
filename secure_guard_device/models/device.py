# -*- coding: utf-8 -*-
import logging
import uuid
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from . import crypto_bridge, device_logic
from .device_logic import STATES

_logger = logging.getLogger(__name__)

OWNER_GROUP = 'secure_guard_device.group_device_owner'
MANAGER_GROUP = 'secure_guard_device.group_device_manager'
LEVEL_GROUP = {'manager': MANAGER_GROUP, 'owner': OWNER_GROUP}

# Fields that only the system (the REST service, crons, owner actions) may change.
PROTECTED = {
    'state', 'presence', 'display_status', 'public_ip', 'last_connection', 'registered_at',
    'agent_version', 'policy_version', 'policy_hash', 'policy_applied_version',
    'policy_applied_on', 'code', 'public_id', 'license_device_id', 'company_id', 'state_reason',
    'decided_by', 'decided_on', 'name', 'last_health_at', 'last_uptime_seconds',
    'last_disk_free_percent', 'last_memory_used_percent', 'last_cpu_load_percent',
    'last_pending_reboot',
}
EVENT_FOR_ACTION = {'approve': 'approved', 'reject': 'rejected', 'suspend': 'suspended',
                    'resume': 'resumed', 'revoke': 'revoked', 'reinstate': 'reinstated'}


class SecureGuardDevice(models.Model):
    """A company computer that runs the Secure Guard agent.

    One row per physical computer (the licensed device behind it). The record is created by the
    agent's first registration in state *pending*; only an owner can approve it. Rows are never
    deleted - revoking is the end state - so the audit trail stays complete.
    """

    _name = 'secure.guard.device'
    _description = 'Secure Guard Registered Device'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'last_connection desc, id desc'

    code = fields.Char(string='Device ID', readonly=True, copy=False, index=True)
    public_id = fields.Char(readonly=True, copy=False, index=True, groups='base.group_no_one')
    name = fields.Char(string='Device name', required=True, readonly=True,
                       help='Reported by the agent.')
    license_device_id = fields.Many2one('secure.guard.license.device', string='Licensed device',
                                        required=True, readonly=True, ondelete='restrict',
                                        index=True)
    company_id = fields.Many2one('res.company', related='license_device_id.company_id',
                                 store=True, index=True)
    fingerprint_short = fields.Char(string='Fingerprint', related='license_device_id.fingerprint_short')
    os = fields.Char(string='Operating system', related='license_device_id.os', store=True)
    os_version = fields.Char(related='license_device_id.os_version')
    agent_install_id = fields.Char(string='Agent installation ID', compute='_compute_install')
    agent_version = fields.Char(readonly=True)

    employee_id = fields.Many2one('hr.employee', string='Assigned employee',
                                  compute='_compute_employee', inverse='_inverse_employee',
                                  store=True, tracking=True, index=True)
    department_id = fields.Many2one('hr.department', related='employee_id.department_id',
                                    store=True, string='Department')
    office_id = fields.Many2one('secure.guard.office', string='Office', tracking=True, index=True,
                                domain="[('company_id', '=', company_id)]")
    suggested_office_id = fields.Many2one('secure.guard.office', compute='_compute_suggestion',
                                          string='Suggested office')

    public_ip = fields.Char(string='Public IP (seen by server)', readonly=True)
    registered_at = fields.Datetime(string='Registration time', readonly=True)
    last_connection = fields.Datetime(readonly=True, index=True)
    presence = fields.Selection([('online', 'Online'), ('offline', 'Offline')], default='offline',
                                readonly=True, index=True)

    state = fields.Selection(STATES, default='pending', required=True, readonly=True, index=True,
                             tracking=True, string='Approval status')
    display_status = fields.Selection(device_logic.DISPLAY_STATUSES, compute='_compute_display',
                                      store=True, index=True, string='Status')
    state_reason = fields.Text(string='Last decision reason', readonly=True)
    decided_by = fields.Many2one('res.users', readonly=True, ondelete='set null')
    decided_on = fields.Datetime(readonly=True)

    policy_version = fields.Integer(readonly=True, default=0)
    policy_hash = fields.Char(readonly=True, groups='base.group_no_one')
    policy_applied_version = fields.Integer(string='Policy applied', readonly=True)
    policy_applied_on = fields.Datetime(readonly=True)

    health_ids = fields.One2many('secure.guard.device.health', 'device_id', readonly=True)
    last_health_at = fields.Datetime(readonly=True)
    last_uptime_seconds = fields.Integer(readonly=True)
    last_disk_free_percent = fields.Float(readonly=True, digits=(5, 1))
    last_memory_used_percent = fields.Float(readonly=True, digits=(5, 1))
    last_cpu_load_percent = fields.Float(readonly=True, digits=(5, 1))
    last_pending_reboot = fields.Boolean(readonly=True)

    log_ids = fields.One2many('secure.guard.device.log', 'device_id', readonly=True)
    note = fields.Text()

    _sql_constraints = [
        ('license_device_uniq', 'unique(license_device_id)',
         'This computer is already registered.'),
        ('code_uniq', 'unique(code)', 'Duplicate device ID.'),
    ]

    # ------------------------------------------------------------------ computed
    @api.depends('license_device_id.employee_id')
    def _compute_employee(self):
        for rec in self:
            rec.employee_id = rec.license_device_id.sudo().employee_id

    def _inverse_employee(self):
        for rec in self:
            rec._require_level('manager')
            rec.license_device_id.sudo().write({'employee_id': rec.employee_id.id or False})
            self.env['secure.guard.device.log'].record(
                rec, 'employee_assigned', actor_type='user', actor_user=self.env.user,
                note=rec.employee_id.sudo().name or _('nobody'),
                details={'employee': rec.employee_id.id or None})

    @api.depends('state', 'presence')
    def _compute_display(self):
        for rec in self:
            rec.display_status = device_logic.display_status(rec.state, rec.presence)

    def _compute_install(self):
        for rec in self:
            act = rec.license_device_id.sudo().activation_ids.filtered(
                lambda a: a.product == 'agent' and a.state == 'active')[:1]
            rec.agent_install_id = act.install_id if act else False

    @api.depends('public_ip', 'company_id')
    def _compute_suggestion(self):
        Office = self.env['secure.guard.office']
        for rec in self:
            rec.suggested_office_id = Office.suggest_for_ip(rec.company_id, rec.public_ip) \
                if rec.public_ip else False

    # ------------------------------------------------------------------ guards
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Computers register themselves; they cannot be created by hand.'))
        for vals in vals_list:
            vals.setdefault('code', self.env['ir.sequence'].sudo().next_by_code(
                'secure.guard.device') or '/')
            vals.setdefault('public_id', uuid.uuid4().hex)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and PROTECTED & set(vals):
            raise AccessError(_('This field is managed by the system: %s') % ', '.join(
                sorted(PROTECTED & set(vals))))
        if 'office_id' in vals and not self.env.su:
            self._require_level('manager')
        old_office = {r.id: r.office_id.id for r in self} if 'office_id' in vals else {}
        res = super().write(vals)
        if 'office_id' in vals:
            for rec in self:
                if old_office.get(rec.id) != rec.office_id.id:
                    self.env['secure.guard.device.log'].record(
                        rec, 'office_assigned', actor_type='user', actor_user=self.env.user,
                        note=rec.office_id.name or _('none'),
                        details={'from': old_office.get(rec.id) or None,
                                 'to': rec.office_id.id or None})
        return res

    def unlink(self):
        raise UserError(_('Computers are never deleted, so that the audit trail stays complete. '
                          'Revoke the computer instead.'))

    def _require_level(self, level):
        if self.env.su:
            return
        if not self.env.user.has_group(LEVEL_GROUP[level]):
            raise AccessError(_('Only %s can do this.') % (
                _('device owners') if level == 'owner' else _('device managers')))

    # ------------------------------------------------------------------ owner actions
    def _transition(self, action, reason=None):
        reason = (reason or '').strip()
        for rec in self:
            try:
                target, level = device_logic.check_transition(action, rec.state)
            except device_logic.TransitionError as exc:
                raise UserError(_('%s: %s.', rec.name, exc)) from None
            rec._require_level(level)
            if action in device_logic.REASON_REQUIRED and not reason:
                raise UserError(_('A reason is required.'))
            if action == 'approve':
                rec._check_ready_for_approval()
            rec._apply_transition(action, target, reason)
        return True

    def _check_ready_for_approval(self):
        self.ensure_one()
        if not self.company_id.sudo().sg_device_require_assignment:
            return
        missing = []
        if not self.employee_id:
            missing.append(_('an assigned employee'))
        if not self.office_id:
            missing.append(_('an office'))
        if missing:
            raise UserError(_('Before approving %(name)s it needs %(what)s.',
                              name=self.name, what=_(' and ').join(missing)))

    def _apply_transition(self, action, target, reason):
        self.ensure_one()
        now = fields.Datetime.now()
        rec = self.sudo().with_context(tracking_disable=False)
        old = rec.state
        rec.write({'state': target, 'state_reason': reason or False,
                   'decided_by': self.env.user.id, 'decided_on': now})
        if target == 'revoked':
            # The installation's credentials die with the approval: it can no longer obtain a
            # token (it may still ask once what its own state is, to learn it was revoked).
            rec.license_device_id.activation_ids.filtered(
                lambda a: a.product == 'agent' and a.state == 'active').sudo()._end(
                    'revoked', _('Computer %s: %s', EVENT_FOR_ACTION[action], reason or '-'),
                    actor_type='user', actor_user=self.env.user)
        if target != 'pending':
            rec.activity_unlink(['mail.mail_activity_data_todo'])
        self.env['secure.guard.device.log'].record(
            rec, EVENT_FOR_ACTION[action], actor_type='user', actor_user=self.env.user,
            note=reason or None, details={'from': old, 'to': target})
        _logger.info('Secure Guard: device %s %s -> %s by user %s', rec.code, old, target,
                     self.env.user.id)

    def action_approve(self):
        return self._transition('approve')

    def action_resume(self):
        return self._transition('resume')

    def action_reinstate(self):
        return self._transition('reinstate')

    def action_use_suggested_office(self):
        self.ensure_one()
        self._require_level('manager')
        if not self.suggested_office_id:
            raise UserError(_('No office matches this computer\'s public address.'))
        self.office_id = self.suggested_office_id
        return True

    def action_open_reason_wizard(self):
        self.ensure_one()
        action = self.env.context.get('sg_reason_action')
        if action not in ('reject', 'suspend', 'revoke'):
            raise UserError(_('Unknown action.'))
        return {
            'type': 'ir.actions.act_window', 'res_model': 'secure.guard.device.reason.wizard',
            'view_mode': 'form', 'target': 'new',
            'context': {'default_device_id': self.id, 'default_action': action},
        }

    def action_verify_log_chain(self):
        self.ensure_one()
        ok, bad = self.env['secure.guard.device.log']._verify_chain_for(self)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _('Event log'), 'sticky': not ok,
                       'type': 'success' if ok else 'danger',
                       'message': _('The log is intact.') if ok else _(
                           'The log was altered: the chain breaks at entry %s.', bad)},
        }

    # ------------------------------------------------------------------ policy
    def _policy_body(self, activation, now):
        """The unsigned policy for this device (version is added by the caller)."""
        self.ensure_one()
        company = self.company_id.sudo()
        return device_logic.build_policy_body(
            tenant=company.sg_tenant_slug, device_id=activation.install_id,
            version=max(self.policy_version, 1), now=now,
            validity_hours=company.sg_policy_validity_hours,
            heartbeat_seconds=company.sg_agent_heartbeat_seconds,
            health_interval_seconds=company.sg_health_interval_seconds)

    def _current_policy_version(self, activation, now=None):
        """Version of the policy this device should be running. The version is bumped
        automatically whenever what the policy says changes (settings, categories)."""
        self.ensure_one()
        now = now or fields.Datetime.now()
        rec = self.sudo()
        probe = rec._policy_body(activation, now)
        digest = crypto_bridge.sha256_hex(crypto_bridge.canonical_json(
            device_logic.policy_content(probe)))
        if rec.policy_hash != digest:
            new_version = rec.policy_version + 1
            rec.with_context(tracking_disable=True).write(
                {'policy_hash': digest, 'policy_version': new_version})
            self.env['secure.guard.device.log'].record(
                rec, 'policy_changed', note=_('Policy version %s', new_version),
                details={'version': new_version})
        return rec.policy_version

    # ------------------------------------------------------------------ crons
    @api.model
    def _cron_mark_offline(self):
        now = fields.Datetime.now()
        for company in self.env['res.company'].sudo().search([]):
            cutoff = now - timedelta(seconds=company.sg_agent_offline_after_seconds)
            stale = self.sudo().search([
                ('company_id', '=', company.id), ('presence', '=', 'online'),
                ('last_connection', '<', cutoff)])
            if stale:
                stale.with_context(tracking_disable=True).write({'presence': 'offline'})
