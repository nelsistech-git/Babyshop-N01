# -*- coding: utf-8 -*-
"""Restaurant / canteen table monitoring: free -> occupied -> needs cleaning -> free, with timers and a manager report."""
import logging
from datetime import timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class CctvTable(models.Model):
    _name = 'cctv.table'
    _description = 'Monitored Table'
    _inherit = ['mail.thread']
    _order = 'camera_id, code'

    name = fields.Char(required=True)
    code = fields.Char(required=True, index=True, help='The id the AI service sends, e.g. T01')
    camera_id = fields.Many2one('cctv.camera', required=True, ondelete='cascade', index=True)
    office_id = fields.Many2one(related='camera_id.office_id', store=True)
    seats = fields.Integer(default=4)
    state = fields.Selection([('free', 'Free'), ('occupied', 'Occupied'), ('needs_cleaning', 'Needs Cleaning')],
                             default='free', required=True, index=True, tracking=True)
    state_since = fields.Datetime(default=fields.Datetime.now)
    people = fields.Integer(string='People Now')
    minutes_in_state = fields.Float(compute='_compute_minutes', string='Minutes in this status')
    timer_label = fields.Char(compute='_compute_minutes')
    session_id = fields.Many2one('cctv.table.session', string='Current Session', ondelete='set null')
    last_cleaned_at = fields.Datetime(readonly=True)
    clean_alerted = fields.Boolean(readonly=True, copy=False)
    stay_alerted = fields.Boolean(readonly=True, copy=False)
    session_ids = fields.One2many('cctv.table.session', 'table_id')
    session_count = fields.Integer(compute='_compute_session_count')
    active = fields.Boolean(default=True)
    color = fields.Integer(compute='_compute_color')

    _sql_constraints = [('code_cam_uniq', 'unique(camera_id, code)', 'This table code already exists on the camera.')]

    @api.depends('state', 'state_since')
    def _compute_minutes(self):
        now = fields.Datetime.now()
        for rec in self:
            mins = max((now - rec.state_since).total_seconds() / 60.0, 0) if rec.state_since else 0.0
            rec.minutes_in_state = mins
            rec.timer_label = '%d:%02d' % (int(mins // 60), int(mins % 60)) if mins >= 60 else '%d:%02d' % (int(mins), int((mins * 60) % 60))

    @api.depends('state')
    def _compute_color(self):
        for rec in self:
            rec.color = {'free': 10, 'occupied': 1, 'needs_cleaning': 2}.get(rec.state, 0)   # green / red / orange

    def _compute_session_count(self):
        data = self.env['cctv.table.session'].read_group([('table_id', 'in', self.ids)], ['table_id'], ['table_id'])
        counts = {d['table_id'][0]: d['table_id_count'] for d in data}
        for rec in self:
            rec.session_count = counts.get(rec.id, 0)

    # ------------------------------------------------------------------ transitions
    def _set_state(self, state, when):
        self.write({'state': state, 'state_since': when, 'clean_alerted': False, 'stay_alerted': False})

    @api.model
    def apply_reading(self, camera, code, occupied, people=0, cleaned=False, when=None):
        """One reading from the AI service for one table. Returns the table."""
        code = (code or '').strip()
        table = self.sudo().search([('camera_id', '=', camera.id), ('code', '=', code)], limit=1)
        if not table:
            table = self.sudo().create({'name': code, 'code': code, 'camera_id': camera.id})
        now = when or fields.Datetime.now()
        Session = self.env['cctv.table.session'].sudo()
        if table.state == 'free':
            if occupied:
                sess = Session.create({'table_id': table.id, 'start': now, 'max_people': people or 1})
                table.write({'session_id': sess.id, 'people': people or 1})
                table._set_state('occupied', now)
        elif table.state == 'occupied':
            sess = table.session_id
            if occupied:
                if people:
                    table.people = people
                    if sess and people > sess.max_people:
                        sess.max_people = people
            else:                                                         # guests left
                if sess:
                    sess.write({'end': now})
                needs = camera.table_cleaning_required
                table.write({'people': 0})
                table._set_state('needs_cleaning' if needs else 'free', now)
                if not needs and sess:
                    sess.cleaned_at = now
        elif table.state == 'needs_cleaning':
            if cleaned:
                table.action_mark_cleaned(when=now)
            elif occupied:                                                # new guests before staff cleaned it
                prev = table.session_ids.sorted('start', reverse=True)[:1]
                if prev and not prev.cleaned_at:
                    prev.write({'cleaned_at': now, 'cleaned_by_seating': True})
                sess = Session.create({'table_id': table.id, 'start': now, 'max_people': people or 1,
                                       'seated_before_clean': True})
                table.write({'session_id': sess.id, 'people': people or 1})
                table._set_state('occupied', now)
        return table

    def action_mark_cleaned(self, when=None):
        now = when or fields.Datetime.now()
        for rec in self.filtered(lambda t: t.state == 'needs_cleaning'):
            prev = rec.session_ids.sorted('start', reverse=True)[:1]
            if prev and not prev.cleaned_at:
                prev.write({'cleaned_at': now, 'cleaned_by': self.env.uid})
            rec.write({'last_cleaned_at': now})
            rec._set_state('free', now)
        return True

    # ------------------------------------------------------------------ cron alerts
    @api.model
    def cron_table_alerts(self):
        get = self.env['ir.config_parameter'].sudo().get_param
        clean_min = int(get('cctv_vision_plus.table_clean_alert_minutes') or 5)
        stay_min = int(get('cctv_vision_plus.table_long_stay_minutes') or 90)
        now = fields.Datetime.now()
        Event = self.env['cctv.event'].sudo()
        for t in self.search([('state', '=', 'needs_cleaning'), ('clean_alerted', '=', False),
                              ('state_since', '<=', now - timedelta(minutes=clean_min))]):
            Event.create({'camera_id': t.camera_id.id, 'detection_type': 'human', 'behavior_type': 'table_not_cleaned',
                          'source_service': 'cctv-vision-tables'})
            self.env['cctv.alert'].sudo().create({
                'name': _('Table %s not cleaned for %d min at %s') % (t.name, clean_min, t.camera_id.name),
                'alert_type': 'other', 'severity': 'low', 'camera_id': t.camera_id.id,
                'office_id': t.camera_id.office_id.id})
            t.clean_alerted = True
        for t in self.search([('state', '=', 'occupied'), ('stay_alerted', '=', False),
                              ('state_since', '<=', now - timedelta(minutes=stay_min))]):
            Event.create({'camera_id': t.camera_id.id, 'detection_type': 'human', 'behavior_type': 'table_long_stay',
                          'source_service': 'cctv-vision-tables'})
            t.stay_alerted = True

    def action_view_sessions(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Sessions - %s') % self.name, 'res_model': 'cctv.table.session',
                'view_mode': 'tree,pivot,form', 'domain': [('table_id', '=', self.id)]}


class CctvTableSession(models.Model):
    _name = 'cctv.table.session'
    _description = 'Table Session (guests seated -> left -> cleaned)'
    _order = 'start desc, id desc'

    table_id = fields.Many2one('cctv.table', required=True, ondelete='cascade', index=True)
    camera_id = fields.Many2one(related='table_id.camera_id', store=True)
    office_id = fields.Many2one(related='table_id.office_id', store=True)
    start = fields.Datetime(required=True, default=fields.Datetime.now, index=True)
    end = fields.Datetime()
    cleaned_at = fields.Datetime()
    cleaned_by = fields.Many2one('res.users')
    cleaned_by_seating = fields.Boolean(help='Never cleaned: the next guests sat down first.')
    seated_before_clean = fields.Boolean(string='Seated on an uncleaned table')
    max_people = fields.Integer()
    duration_minutes = fields.Float(compute='_compute_durations', store=True, group_operator='avg', string='Stay (min)')
    clean_wait_minutes = fields.Float(compute='_compute_durations', store=True, group_operator='avg',
                                      string='Wait for cleaning (min)')

    @api.depends('start', 'end', 'cleaned_at')
    def _compute_durations(self):
        for rec in self:
            rec.duration_minutes = (rec.end - rec.start).total_seconds() / 60.0 if rec.end and rec.start else 0.0
            rec.clean_wait_minutes = (rec.cleaned_at - rec.end).total_seconds() / 60.0 if rec.cleaned_at and rec.end else 0.0
