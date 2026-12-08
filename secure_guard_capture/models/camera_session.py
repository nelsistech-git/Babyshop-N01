# -*- coding: utf-8 -*-
import logging
import uuid
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from . import capture_logic as cl

_logger = logging.getLogger(__name__)

END_BY = [('employee', 'Employee'), ('admin', 'Administrator'), ('timeout', 'Time limit reached'),
          ('policy', 'Permission withdrawn'), ('revoked', 'Computer suspended or revoked'),
          ('agent_stopped', 'Agent stopped')]
STATES = [('requested', 'Requested'), ('offered', 'Shown to employee'), ('active', 'Active'),
          ('ended', 'Ended'), ('declined', 'Declined by employee'), ('expired', 'Expired'),
          ('cancelled', 'Cancelled')]
AUDIT_FOR = {'offer': 'camera_offered', 'allow': 'camera_started', 'decline': 'camera_declined',
             'end': 'camera_ended', 'expire': 'camera_expired', 'cancel': 'camera_cancelled'}


class SecureGuardCameraSession(models.Model):
    """A camera session: asked for by an authorised administrator, accepted by the employee ON the
    computer, visible while it runs, ended by either side, and written to the audit log at every step.

    Nothing here can switch a camera on. The record is the permission and the evidence; the agent
    needs a signed offer from this record and the employee's click before it does anything.
    """

    _name = 'secure.guard.camera.session'
    _description = 'Secure Guard Camera Session'
    _order = 'requested_at desc, id desc'

    name = fields.Char(compute='_compute_name')
    public_id = fields.Char(string='Session ID', readonly=True, copy=False, index=True,
                            default=lambda s: uuid.uuid4().hex)
    device_id = fields.Many2one('secure.guard.device', required=True, readonly=True,
                                ondelete='restrict', index=True)
    company_id = fields.Many2one('res.company', related='device_id.company_id', store=True,
                                 index=True)
    employee_id = fields.Many2one('hr.employee', readonly=True, index=True,
                                  help='Employee assigned to the computer when it was requested.')
    state = fields.Selection(STATES, required=True, readonly=True, default='requested', index=True)
    reason = fields.Text(required=True, readonly=True,
                         help='Shown to the employee together with the name of the requester.')
    max_seconds = fields.Integer(string='Time limit (seconds)', required=True, readonly=True)
    requested_by_id = fields.Many2one('res.users', string='Requested by', required=True,
                                      readonly=True, ondelete='restrict')
    requested_by_name = fields.Char(string='Requester (as shown to the employee)', readonly=True)
    requested_at = fields.Datetime(required=True, readonly=True, index=True)
    offered_at = fields.Datetime(string='First shown to the employee', readonly=True)
    decided_at = fields.Datetime(string='Employee answered', readonly=True)
    consent_account = fields.Char(string='Consenting account', readonly=True,
                                  help='The operating-system account that pressed Allow on the computer.')
    started_at = fields.Datetime(readonly=True)
    ended_at = fields.Datetime(readonly=True)
    ended_by = fields.Selection(END_BY, readonly=True)
    ended_by_user_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    end_note = fields.Char(readonly=True)
    duration_seconds = fields.Integer(compute='_compute_duration', store=True)

    _sql_constraints = [('public_id_uniq', 'unique(public_id)', 'Duplicate session id.')]

    def _compute_name(self):
        for rec in self:
            rec.name = _('Camera session %s', rec.id or '')

    @api.depends('started_at', 'ended_at')
    def _compute_duration(self):
        for rec in self:
            rec.duration_seconds = int((rec.ended_at - rec.started_at).total_seconds()) \
                if rec.started_at and rec.ended_at else 0

    # ------------------------------------------------------------------ guards
    def write(self, vals):
        if not self.env.su:
            raise AccessError(_('Camera sessions change through their buttons only.'))
        return super().write(vals)

    def unlink(self):
        raise UserError(_('Camera sessions are never deleted: they are audit evidence.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Use "Request camera session" on the computer.'))
        return super().create(vals_list)

    # ------------------------------------------------------------------ requesting
    @api.model
    def _request(self, device, reason, seconds):
        """Create a request after every gate has passed. Owner only. -> the session."""
        device.ensure_one()
        user = self.env.user
        if not self.env.su and not user.has_group('secure_guard_device.group_device_owner'):
            raise AccessError(_('Only device owners can request a camera session.'))
        dev = device.sudo()
        company = dev.company_id
        blocked = cl.camera_gate(
            dev.state, True, company.sg_cap_camera_enabled, dev.cap_camera,
            'camera' in dev._monitor_enabled_options())
        if blocked:
            self.env['secure.guard.capture.audit'].record(
                dev, 'camera_blocked', actor_type='user', actor_user=user, note=blocked,
                details={'reason': blocked})
            raise UserError({
                'device_not_approved': _('The computer is not approved.'),
                'company_disabled': _('The company has not allowed camera sessions (company settings).'),
                'device_not_permitted': _('Camera sessions are not permitted for this computer. '
                                          'Enable "Camera sessions may be requested" first.'),
                'notice_not_acknowledged': _('The employee has not acknowledged the current '
                                             'monitoring notice on this computer yet.'),
            }[blocked])
        try:
            reason, seconds = cl.validate_camera_request(reason, seconds,
                                                         company.sg_cap_camera_max_seconds)
        except cl.CaptureError as exc:
            raise UserError({
                'bad_reason': _('Write the reason the employee will read (%s-%s characters).',
                                cl.CAMERA_REASON_MIN, cl.CAMERA_REASON_MAX),
                'bad_duration': _('The duration must be between %s seconds and the company limit '
                                  '(%s seconds).', cl.CAMERA_MIN_SECONDS, company.sg_cap_camera_max_seconds),
            }[exc.code]) from None
        if self.sudo().search_count([('device_id', '=', dev.id),
                                     ('state', 'in', ('requested', 'offered', 'active'))]):
            raise UserError(_('This computer already has an open camera session or request.'))
        now = fields.Datetime.now().replace(microsecond=0)
        session = self.sudo().create({
            'device_id': dev.id, 'employee_id': dev.employee_id.id or False, 'reason': reason,
            'max_seconds': seconds, 'requested_by_id': user.id, 'requested_by_name': user.name,
            'requested_at': now,
        })
        self.env['secure.guard.capture.audit'].record(
            dev, 'camera_requested', actor_type='user', actor_user=user, session=session,
            note=reason, details={'max_seconds': seconds})
        session._notify_employee()
        return session

    def _notify_employee(self):
        """Best effort e-mail/chatter to the assigned employee. The authoritative notification is the
        consent dialog on the computer; a mail problem must never block or fail the request."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                partner = self.device_id.sudo().employee_id.work_contact_id
                if partner:
                    self.device_id.sudo().message_post(
                        subject=_('Camera session requested for your computer'),
                        body=_('%(who)s asked for a camera session on %(device)s: "%(why)s". '
                               'Nothing starts unless you choose Allow on the computer.',
                               who=self.requested_by_name, device=self.device_id.name, why=self.reason),
                        partner_ids=partner.ids, message_type='notification',
                        subtype_xmlid='mail.mt_note')
        except Exception:  # noqa: BLE001
            _logger.exception('Secure Guard: could not notify the employee about camera session %s', self.id)

    # ------------------------------------------------------------------ state machine
    def _apply(self, event, actor_type='system', actor_user=None, actor_name=None, ip=None, note=None,
               ended_by=None, account=None):
        """Apply one event through the shared table (capture_logic.camera_next), set the matching
        timestamps and write the audit entry. Raises cl.CameraTransitionError when not allowed."""
        self.ensure_one()
        rec = self.sudo()
        target = cl.camera_next(rec.state, event)
        now = fields.Datetime.now().replace(microsecond=0)
        vals = {'state': target}
        if event == 'offer' and not rec.offered_at:
            vals['offered_at'] = now
        if event in ('allow', 'decline'):
            vals.update(decided_at=now, consent_account=(account or '')[:128] or False)
        if event == 'allow':
            vals['started_at'] = now
        if event == 'end':
            vals.update(ended_at=now, ended_by=ended_by, end_note=(note or '')[:200] or False,
                        ended_by_user_id=actor_user.id if actor_user else False)
        previous = rec.state
        rec.write(vals)
        if event == 'offer' and previous == 'offered':
            return rec                   # repeated fetch of the same request: nothing to record
        self.env['secure.guard.capture.audit'].record(
            rec.device_id, AUDIT_FOR[event], actor_type=actor_type, actor_user=actor_user,
            actor_name=actor_name, ip=ip, session=rec, note=note,
            details={'from': previous, 'to': target, 'ended_by': ended_by, 'account': account or None,
                     'max_seconds': rec.max_seconds})
        return rec

    def _close_open(self, ended_by, note):
        """End or cancel every open session of these records (permission withdrawn, computer
        suspended/revoked, ...)."""
        for rec in self.sudo().filtered(lambda s: s.state in ('requested', 'offered', 'active')):
            if rec.state == 'active':
                rec._apply('end', ended_by=ended_by, note=note)
            else:
                rec._apply('cancel', note=note)

    # ------------------------------------------------------------------ buttons
    def action_cancel(self):
        for rec in self:
            rec.device_id._require_level('owner')
            if rec.state not in ('requested', 'offered'):
                raise UserError(_('Only an open request can be cancelled.'))
            rec._apply('cancel', actor_type='user', actor_user=self.env.user,
                       note=_('Cancelled by %s.', self.env.user.name))
        return True

    def action_end(self):
        """Stop a running session now. A manager may do it (it only ever reduces access)."""
        for rec in self:
            rec.device_id._require_level('manager')
            if rec.state != 'active':
                raise UserError(_('This session is not running.'))
            rec._apply('end', actor_type='user', actor_user=self.env.user, ended_by='admin',
                       note=_('Ended by %s.', self.env.user.name))
        return True

    # ------------------------------------------------------------------ housekeeping
    @api.model
    def _cron_maintain(self):
        """Close what nobody closed: unanswered requests expire, a session whose computer never
        reported the end (power loss) is closed once its limit plus a grace period has passed."""
        now = fields.Datetime.now()
        for rec in self.sudo().search([('state', 'in', ('requested', 'offered'))]):
            if cl.camera_request_expired(rec.requested_at, now):
                rec._apply('expire', note=_('Not answered within %s minutes.',
                                            int(cl.CAMERA_REQUEST_TTL.total_seconds() // 60)))
        for rec in self.sudo().search([('state', '=', 'active')]):
            if cl.camera_overdue(rec.started_at, rec.max_seconds, now):
                rec._apply('end', ended_by='timeout',
                           note=_('The computer did not report the end; closed by the server.'))
        return True
