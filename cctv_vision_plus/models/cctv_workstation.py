# -*- coding: utf-8 -*-
"""Workstation status board (reel: desks shown as DETECTING / WORKING / ABSENT / PHONE USAGE) with history
and automatic AI events that feed the existing employee scoring."""
import logging
from datetime import timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

_STATUS = [('detecting', 'Detecting'), ('working', 'Working'), ('idle', 'Idle'), ('phone', 'Phone usage'),
           ('absent', 'Absent')]
# status -> (event behaviour, system parameter holding the minutes before an event is raised, default minutes)
_EVENT_RULES = {'absent': ('left_station', 'cctv_vision_plus.desk_absent_minutes', 10),
                'phone': ('phone_usage', 'cctv_vision_plus.desk_phone_minutes', 3),
                'idle': ('idle', 'cctv_vision_plus.desk_idle_minutes', 15)}


class CctvWorkstation(models.Model):
    _name = 'cctv.workstation'
    _description = 'Monitored Workstation / Desk'
    _order = 'camera_id, code'

    name = fields.Char(required=True)
    code = fields.Char(required=True, index=True, help='The id the AI service sends, e.g. D01')
    camera_id = fields.Many2one('cctv.camera', required=True, ondelete='cascade', index=True)
    office_id = fields.Many2one(related='camera_id.office_id', store=True)
    department_id = fields.Many2one(related='camera_id.department_id', store=True)
    employee_id = fields.Many2one('hr.employee', string='Assigned Employee')
    status = fields.Selection(_STATUS, default='detecting', required=True, index=True)
    status_since = fields.Datetime(default=fields.Datetime.now)
    minutes_in_status = fields.Float(compute='_compute_minutes')
    timer_label = fields.Char(compute='_compute_minutes')
    alerted = fields.Boolean(readonly=True, copy=False)
    color = fields.Integer(compute='_compute_color')
    log_ids = fields.One2many('cctv.workstation.log', 'workstation_id')
    active = fields.Boolean(default=True)

    _sql_constraints = [('code_cam_uniq', 'unique(camera_id, code)', 'This desk code already exists on the camera.')]

    @api.depends('status', 'status_since')
    def _compute_minutes(self):
        now = fields.Datetime.now()
        for rec in self:
            mins = max((now - rec.status_since).total_seconds() / 60.0, 0) if rec.status_since else 0.0
            rec.minutes_in_status = mins
            rec.timer_label = '%d:%02d' % (int(mins), int((mins * 60) % 60))

    @api.depends('status')
    def _compute_color(self):
        for rec in self:
            rec.color = {'working': 10, 'detecting': 0, 'idle': 3, 'phone': 1, 'absent': 1}.get(rec.status, 0)

    @api.model
    def apply_reading(self, camera, code, status, snapshot=None, when=None):
        code = (code or '').strip()
        if status not in dict(_STATUS):
            return self.browse()
        ws = self.sudo().search([('camera_id', '=', camera.id), ('code', '=', code)], limit=1)
        if not ws:
            ws = self.sudo().create({'name': code, 'code': code, 'camera_id': camera.id})
        now = when or fields.Datetime.now()
        Log = self.env['cctv.workstation.log'].sudo()
        if ws.status != status:
            open_log = Log.search([('workstation_id', '=', ws.id), ('end', '=', False)], limit=1)
            if open_log:
                open_log.end = now
            if status != 'detecting':          # 'detecting' is the tracker warming up, not a work state
                Log.create({'workstation_id': ws.id, 'status': status, 'start': now})
            ws.write({'status': status, 'status_since': now, 'alerted': False})
        ws._maybe_raise_event(snapshot)
        return ws

    def _maybe_raise_event(self, snapshot=None):
        self.ensure_one()
        rule = _EVENT_RULES.get(self.status)
        if not rule or self.alerted:
            return
        behavior, param, default = rule
        minutes = int(self.env['ir.config_parameter'].sudo().get_param(param) or default)
        if self.status_since > fields.Datetime.now() - timedelta(minutes=minutes):
            return
        person = False
        if self.employee_id:
            mon = self.env['cctv.employee.monitor'].sudo().search([('employee_id', '=', self.employee_id.id)], limit=1)
            person = mon.person_id.id or False
        vals = {'camera_id': self.camera_id.id, 'detection_type': 'human', 'behavior_type': behavior,
                'person_id': person, 'source_service': 'cctv-vision-desk', 'track_ref': 'desk-%s' % self.code}
        if snapshot:
            vals['snapshot'] = snapshot
        self.env['cctv.event'].sudo().create(vals)
        self.alerted = True


class CctvWorkstationLog(models.Model):
    _name = 'cctv.workstation.log'
    _description = 'Workstation Status History'
    _order = 'start desc, id desc'

    workstation_id = fields.Many2one('cctv.workstation', required=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one(related='workstation_id.employee_id', store=True)
    camera_id = fields.Many2one(related='workstation_id.camera_id', store=True)
    status = fields.Selection([s for s in _STATUS if s[0] != 'detecting'], required=True, index=True)
    start = fields.Datetime(required=True, index=True)
    end = fields.Datetime()
    duration_minutes = fields.Float(compute='_compute_duration', store=True)

    @api.depends('start', 'end')
    def _compute_duration(self):
        for rec in self:
            rec.duration_minutes = (rec.end - rec.start).total_seconds() / 60.0 if rec.end and rec.start else 0.0

    @api.model
    def _gc_old(self):
        self.sudo().search([('start', '<', fields.Datetime.now() - timedelta(days=90))]).unlink()
