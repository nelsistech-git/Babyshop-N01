# -*- coding: utf-8 -*-
"""Incident management & resolution tracking (SRS 08) + emergency response for fire/smoke (06)
+ classification of suspicious activity (07)."""
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_FALLBACK = lambda recs: recs.write({'incident_type': 'emergency'})   # uninstall safety for new selection values


class CctvIncidentAction(models.Model):
    """Action history: every state change, assignment, note and escalation, with who and when."""
    _name = 'cctv.incident.action'
    _description = 'Incident Action History'
    _order = 'date desc, id desc'

    incident_id = fields.Many2one('cctv.incident', required=True, ondelete='cascade', index=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    user_id = fields.Many2one('res.users', default=lambda self: self.env.user, required=True)
    kind = fields.Selection([
        ('note', 'Note'), ('state', 'Status change'), ('assignment', 'Assignment'),
        ('response', 'Emergency response'), ('escalation', 'Escalation'), ('evidence', 'Evidence')],
        default='note', required=True)
    text = fields.Char(required=True, string='What was done')


class CctvIncident(models.Model):
    _inherit = 'cctv.incident'

    incident_type = fields.Selection(selection_add=[
        ('suspicious', 'Suspicious Activity'), ('unauthorized_access', 'Unauthorized Access'),
        ('loitering', 'Loitering'), ('crowd', 'Abnormal Crowd Gathering'), ('vandalism', 'Vandalism'),
        ('smoke', 'Smoke'), ('safety', 'Safety / PPE'), ('other', 'Other'),
    ], ondelete={k: _FALLBACK for k in ('suspicious', 'unauthorized_access', 'loitering', 'crowd', 'vandalism',
                                        'smoke', 'safety', 'other')})
    reference = fields.Char(readonly=True, copy=False, default=lambda self: _('New'), index=True)
    priority = fields.Selection([('low', 'Low'), ('normal', 'Normal'), ('high', 'High'), ('critical', 'Critical')],
                                default='normal', tracking=True, index=True)
    source = fields.Selection([('ai', 'AI detection'), ('manual', 'Registered manually')], default='manual', index=True)
    reported_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    detected_at = fields.Datetime(string='Event Time', default=fields.Datetime.now, help='When the event happened (AI event time).')
    floor_id = fields.Many2one(related='camera_id.floor_id', store=True)
    department_id = fields.Many2one(related='camera_id.department_id', store=True)
    location_text = fields.Char(compute='_compute_location', store=True, string='Location')

    # evidence
    snapshot = fields.Binary(related='event_id.snapshot', string='Snapshot')
    clip_player = fields.Html(related='event_id.clip_player', sanitize=False)
    has_clip = fields.Boolean(related='event_id.has_clip')
    attachment_count = fields.Integer(compute='_compute_attachment_count', string='Evidence Files')

    # investigation
    investigation_notes = fields.Text(tracking=False)
    root_cause = fields.Text()
    corrective_action = fields.Text()
    action_ids = fields.One2many('cctv.incident.action', 'incident_id', string='Action History')

    # emergency / SLA tracking
    acknowledged_at = fields.Datetime(readonly=True, copy=False)
    acknowledged_by = fields.Many2one('res.users', readonly=True, copy=False)
    on_site_at = fields.Datetime(string='Responder On Site', readonly=True, copy=False)
    all_clear_at = fields.Datetime(readonly=True, copy=False)
    response_minutes = fields.Float(compute='_compute_sla', store=True, string='Response Time (min)',
                                    help='From the event until someone acknowledged it.')
    resolution_minutes = fields.Float(compute='_compute_sla', store=True, string='Resolution Time (min)')
    escalated = fields.Boolean(readonly=True, copy=False)
    is_emergency = fields.Boolean(compute='_compute_is_emergency', store=True)

    @api.depends('camera_id', 'office_id', 'floor_id', 'department_id')
    def _compute_location(self):
        for rec in self:
            parts = [rec.office_id.name, rec.floor_id.name, rec.department_id.name, rec.camera_id.name]
            rec.location_text = ' › '.join(p for p in parts if p) or False

    @api.depends('incident_type')
    def _compute_is_emergency(self):
        for rec in self:
            rec.is_emergency = rec.incident_type in ('fire', 'smoke', 'emergency')

    @api.depends('detected_at', 'create_date', 'acknowledged_at', 'closed_date')
    def _compute_sla(self):
        for rec in self:
            start = rec.detected_at or rec.create_date
            rec.response_minutes = ((rec.acknowledged_at - start).total_seconds() / 60.0) if (start and rec.acknowledged_at) else 0.0
            rec.resolution_minutes = ((rec.closed_date - start).total_seconds() / 60.0) if (start and rec.closed_date) else 0.0

    def _compute_attachment_count(self):
        data = self.env['ir.attachment'].read_group([('res_model', '=', 'cctv.incident'), ('res_id', 'in', self.ids)],
                                                    ['res_id'], ['res_id'])
        counts = {d['res_id']: d['res_id_count'] for d in data}
        for rec in self:
            rec.attachment_count = counts.get(rec.id, 0)

    # ------------------------------------------------------------------ create / write
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('reference') or vals.get('reference') == _('New'):
                vals['reference'] = self.env['ir.sequence'].next_by_code('cctv.incident') or _('New')
            if vals.get('event_id'):
                vals.setdefault('source', 'ai')
        recs = super().create(vals_list)
        for rec in recs:
            rec._init_from_event()
            rec._log(_('Incident registered (%s).') % dict(rec._fields['source'].selection).get(rec.source), 'state')
        return recs

    def _init_from_event(self):
        self.ensure_one()
        ev = self.event_id
        if ev:
            rank = ev._severity()
            self.detected_at = ev.event_time
            self.priority = {'critical': 'critical', 'high': 'high', 'medium': 'normal', 'low': 'low'}.get(rank, 'normal')
        if self.incident_type in ('fire', 'smoke'):
            self.priority = 'critical'
        self._auto_assign()

    def _auto_assign(self):
        """Default responder from system parameter cctv_vision_plus.incident_assignee (user id)."""
        self.ensure_one()
        if self.assigned_to:
            return
        uid = int(self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.incident_assignee') or 0)
        user = self.env['res.users'].sudo().browse(uid).exists() if uid else self.env['res.users']
        if user and (self.priority in ('high', 'critical') or self.is_emergency):
            self.sudo().assigned_to = user.id

    def write(self, vals):
        before = {r.id: (r.state, r.assigned_to) for r in self} if ('state' in vals or 'assigned_to' in vals) else {}
        res = super().write(vals)
        for rec in self:
            old_state, old_user = before.get(rec.id, (rec.state, rec.assigned_to))
            if 'state' in vals and rec.state != old_state:
                rec._log(_('Status: %s → %s') % (dict(rec._fields['state'].selection).get(old_state),
                                                 dict(rec._fields['state'].selection).get(rec.state)), 'state')
            if 'assigned_to' in vals and rec.assigned_to != old_user:
                rec._log(_('Assigned to %s') % (rec.assigned_to.name or _('nobody')), 'assignment')
                if rec.assigned_to and rec.assigned_to != self.env.user:
                    rec.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=rec.assigned_to.id,
                                                 summary=_('Incident %s assigned to you') % rec.reference,
                                                 note=rec.location_text or '')
        return res

    def _log(self, text, kind='note'):
        self.ensure_one()
        self.env['cctv.incident.action'].sudo().create({'incident_id': self.id, 'text': text[:250], 'kind': kind,
                                                         'user_id': self.env.uid})

    # ------------------------------------------------------------------ emergency response buttons
    def action_acknowledge(self):
        """First person to take responsibility. Operators may do this although they cannot edit incidents."""
        for rec in self.filtered(lambda r: not r.acknowledged_at):
            rec.sudo().write({'acknowledged_at': fields.Datetime.now(), 'acknowledged_by': self.env.uid})
            rec._log(_('Acknowledged - responding.'), 'response')
            if not rec.assigned_to:
                rec.sudo().assigned_to = self.env.uid
            if rec.state == 'open':
                rec.sudo().state = 'investigation'
        return True

    def action_on_site(self):
        for rec in self:
            if not rec.acknowledged_at:
                rec.action_acknowledge()
            rec.sudo().on_site_at = fields.Datetime.now()
            rec._log(_('Responder on site.'), 'response')
        return True

    def action_all_clear(self):
        for rec in self:
            rec.sudo().all_clear_at = fields.Datetime.now()
            rec._log(_('All clear declared.'), 'response')
        return True

    def action_reopen(self):
        self.sudo().write({'state': 'investigation', 'closed_date': False})
        return True

    def action_close(self):
        for rec in self:
            if not (rec.resolution_notes or rec.corrective_action):
                raise UserError(_('Write how it was resolved (Resolution notes or Corrective action) before closing "%s".')
                                % rec.reference)
        return super().action_close()

    def action_view_attachments(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Attachments'), 'res_model': 'ir.attachment',
                'view_mode': 'kanban,tree,form', 'domain': [('res_model', '=', 'cctv.incident'), ('res_id', '=', self.id)],
                'context': {'default_res_model': 'cctv.incident', 'default_res_id': self.id}}

    def action_play_clip(self):
        self.ensure_one()
        if not self.event_id:
            raise UserError(_('This incident has no AI event, so there is no camera footage.'))
        return self.event_id.action_play_clip()

    def action_attach_event_media(self):
        """Copy the event snapshot / stored clip into the incident attachments (evidence stays if the event is purged)."""
        Att = self.env['ir.attachment'].sudo()
        for rec in self.filtered('event_id'):
            ev = rec.event_id.sudo()
            if ev.snapshot:
                Att.create({'name': 'snapshot_%s.jpg' % rec.reference.replace('/', '-'), 'datas': ev.snapshot,
                            'res_model': 'cctv.incident', 'res_id': rec.id, 'mimetype': 'image/jpeg'})
            if ev.has_clip and ev._clip_holder().clip:
                Att.create({'name': 'clip_%s.mp4' % rec.reference.replace('/', '-'), 'datas': ev._clip_holder().clip,
                            'res_model': 'cctv.incident', 'res_id': rec.id, 'mimetype': 'video/mp4'})
            rec._log(_('Event snapshot / clip attached as evidence.'), 'evidence')
        return True

    # ------------------------------------------------------------------ escalation
    @api.model
    def cron_escalate_unacknowledged(self):
        """Critical / emergency incidents nobody acknowledged within N minutes go to every Security Manager."""
        minutes = int(self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.escalate_after_minutes') or 5)
        cutoff = fields.Datetime.now() - timedelta(minutes=minutes)
        group = self.env.ref('cctv_management.group_cctv_security_manager')
        managers = self.env['res.users'].sudo().search([('groups_id', 'in', group.id)])
        rows = self.search([('state', '=', 'open'), ('acknowledged_at', '=', False), ('escalated', '=', False),
                            ('priority', '=', 'critical'), ('create_date', '<=', cutoff)])
        for rec in rows:
            for user in managers:
                rec.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                             summary=_('ESCALATION: %s not acknowledged') % rec.reference,
                                             note=rec.location_text or '')
            rec.sudo().escalated = True
            rec._log(_('Not acknowledged after %s min - escalated to %s Security Manager(s).') % (minutes, len(managers)),
                     'escalation')
