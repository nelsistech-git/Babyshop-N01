# -*- coding: utf-8 -*-
"""Traffic violations seen by cameras: red-light running, wrong way, no helmet, speeding, illegal parking.
Evidence only - a person confirms before anything leaves the system (no automatic fines)."""
from odoo import _, api, fields, models

from ..utils import iso6346  # normalize()


class CctvTrafficViolation(models.Model):
    _name = 'cctv.traffic.violation'
    _description = 'Traffic Violation (AI evidence)'
    _inherit = ['mail.thread']
    _order = 'event_time desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    camera_id = fields.Many2one('cctv.camera', required=True, ondelete='cascade', index=True)
    office_id = fields.Many2one(related='camera_id.office_id', store=True)
    event_time = fields.Datetime(default=fields.Datetime.now, required=True, index=True)
    violation_type = fields.Selection([
        ('red_light', 'Red-light running'), ('wrong_way', 'Wrong-way driving'),
        ('no_helmet', 'Rider without helmet'), ('speeding', 'Speeding'),
        ('illegal_parking', 'Illegal parking'), ('stop_line', 'Stop-line crossing'),
        ('other', 'Other')], required=True, default='red_light', index=True)
    vehicle_type = fields.Selection([('car', 'Car'), ('truck', 'Truck'), ('bike', 'Motorcycle'), ('bus', 'Bus'),
                                     ('other', 'Other')], default='car')
    license_plate = fields.Char(index=True)
    plate_key = fields.Char(compute='_compute_plate_key', store=True, index=True)
    vehicle_brand = fields.Char(string='Make')
    speed_kph = fields.Float(string='Speed (km/h)')
    signal_state = fields.Selection([('red', 'Red'), ('yellow', 'Yellow'), ('green', 'Green'), ('unknown', 'Unknown')],
                                    default='unknown')
    seconds_after_red = fields.Float(string='Seconds after red')
    confidence = fields.Float(string='AI Confidence (%)')
    snapshot = fields.Binary(attachment=True)
    event_id = fields.Many2one('cctv.event', string='AI Event')
    vehicle_log_id = fields.Many2one('cctv.vehicle.log')
    clip_player = fields.Html(related='event_id.clip_player', sanitize=False)
    has_clip = fields.Boolean(related='event_id.has_clip')
    previous_count = fields.Integer(compute='_compute_previous_count', string='Earlier violations (same plate)')
    state = fields.Selection([('new', 'New'), ('confirmed', 'Confirmed'), ('dismissed', 'False alarm'),
                              ('reported', 'Reported to authority')], default='new', tracking=True, index=True)
    note = fields.Text()

    @api.depends('violation_type', 'license_plate', 'camera_id')
    def _compute_name(self):
        labels = dict(self._fields['violation_type'].selection)
        for rec in self:
            rec.name = '%s - %s (%s)' % (labels.get(rec.violation_type, ''), rec.license_plate or _('plate unread'),
                                         rec.camera_id.name or '')

    @api.depends('license_plate')
    def _compute_plate_key(self):
        for rec in self:
            rec.plate_key = iso6346.normalize(rec.license_plate)

    def _compute_previous_count(self):
        for rec in self:
            rec.previous_count = self.search_count([('plate_key', '=', rec.plate_key), ('id', '!=', rec.id),
                                                    ('state', 'in', ('new', 'confirmed', 'reported'))]) if rec.plate_key else 0

    def action_play_clip(self):
        self.ensure_one()
        return self.event_id.action_play_clip()

    def action_confirm(self):
        self.write({'state': 'confirmed'})

    def action_dismiss(self):
        self.write({'state': 'dismissed'})

    def action_reported(self):
        self.write({'state': 'reported'})

    _BEHAVIOR = {'red_light': 'red_light_running', 'stop_line': 'red_light_running', 'wrong_way': 'wrong_direction', 'speeding': 'speeding',
                 'no_helmet': 'no_helmet', 'illegal_parking': 'illegal_parking'}

    @api.model
    def register_violation(self, camera, vals):
        """Create the violation and its cctv.event (so Live Monitor, Drive and review keep working)."""
        vtype = vals.get('violation_type') or 'red_light'
        extra = vals.get('_event_extra') or {}
        event = self.env['cctv.event'].sudo().create(dict(extra, **{
            'camera_id': camera.id, 'detection_type': 'vehicle',
            'behavior_type': self._BEHAVIOR.get(vtype, 'none'),
            'confidence': vals.get('confidence', 0.0), 'snapshot': vals.get('snapshot') or False,
            'source_service': vals.get('source_service') or 'cctv-vision-plus',
        }))
        clean = {k: v for k, v in vals.items() if k not in ('source_service', '_event_extra')}
        if not clean.get('snapshot') and event.snapshot:       # Odoo grabbed one from the camera
            clean['snapshot'] = event.snapshot
        return self.create(dict(clean, camera_id=camera.id, event_id=event.id))
