# -*- coding: utf-8 -*-
"""Vehicle speed estimation (reel: 'vehicle tracking & speed estimation'): samples, bands, speeding violations."""
from datetime import timedelta

from odoo import _, api, fields, models


class CctvTrafficViolationSpeed(models.Model):
    _inherit = 'cctv.traffic.violation'

    track_ref = fields.Char(string='Track ID', index=True, help='Tracker id, used to raise ONE speeding violation per vehicle pass.')


class CctvSpeedSample(models.Model):
    _name = 'cctv.speed.sample'
    _description = 'Vehicle Speed Sample'
    _order = 'sample_time desc, id desc'

    camera_id = fields.Many2one('cctv.camera', required=True, ondelete='cascade', index=True)
    office_id = fields.Many2one(related='camera_id.office_id', store=True)
    sample_time = fields.Datetime(default=fields.Datetime.now, required=True, index=True)
    track_ref = fields.Char(string='Track ID', index=True)
    vehicle_type = fields.Selection([('car', 'Car'), ('bike', 'Motorcycle'), ('truck', 'Truck'), ('bus', 'Bus'),
                                     ('other', 'Other')], default='car')
    speed_kph = fields.Float(string='Speed (km/h)', group_operator='avg')
    lane = fields.Integer()
    direction = fields.Selection([('towards', 'Towards camera'), ('away', 'Away from camera'), ('unknown', 'Unknown')],
                                 default='unknown')
    band = fields.Selection([('green', 'Normal'), ('yellow', 'Fast'), ('red', 'Over limit')], compute='_compute_band',
                            store=True, index=True)
    is_speeding = fields.Boolean(compute='_compute_band', store=True)

    @api.depends('speed_kph', 'camera_id.speed_limit_kph')
    def _compute_band(self):
        get = self.env['ir.config_parameter'].sudo().get_param
        low = float(get('cctv_vision_plus.speed_band_low') or 60)
        grace = float(get('cctv_vision_plus.speed_grace_kph') or 0)
        for rec in self:
            limit = (rec.camera_id.speed_limit_kph or 80.0) + grace
            rec.is_speeding = rec.speed_kph > limit
            rec.band = 'red' if rec.is_speeding else ('yellow' if rec.speed_kph >= low else 'green')

    @api.model
    def register_samples(self, camera, vehicles, snapshot=None):
        """vehicles: [{track_id, vehicle_type, speed_kph, lane, direction, plate}]. Returns (stored, violations)."""
        Violation = self.env['cctv.traffic.violation'].sudo()
        since = fields.Datetime.now() - timedelta(minutes=10)
        vals, over = [], []
        for v in vehicles or []:
            try:
                speed = float(v.get('speed_kph'))
            except (TypeError, ValueError):
                continue
            if speed < 0 or speed > 400:          # a calibration slip, not a vehicle
                continue
            vtype = v.get('vehicle_type') if v.get('vehicle_type') in ('car', 'bike', 'truck', 'bus') else 'other'
            vals.append({'camera_id': camera.id, 'track_ref': str(v.get('track_id') or ''), 'vehicle_type': vtype,
                         'speed_kph': speed, 'lane': int(v.get('lane') or 0),
                         'direction': v.get('direction') if v.get('direction') in ('towards', 'away') else 'unknown'})
            over.append(v)
        recs = self.create(vals)
        violations = Violation.browse()
        worst = {}
        for rec, v in zip(recs, over):
            if not rec.is_speeding:
                continue
            ref = rec.track_ref
            if ref and (Violation.search_count([('camera_id', '=', camera.id), ('track_ref', '=', ref),
                                                ('violation_type', '=', 'speeding'), ('event_time', '>=', since)])
                        or ref in worst):
                continue
            worst[ref or id(rec)] = True
            violations |= Violation.register_violation(camera, {
                'violation_type': 'speeding', 'vehicle_type': rec.vehicle_type if rec.vehicle_type != 'other' else 'car',
                'speed_kph': rec.speed_kph, 'license_plate': v.get('plate') or False, 'track_ref': ref or False,
                'snapshot': snapshot or False, 'source_service': 'cctv-vision-speed'})
        return len(recs), violations

    @api.model
    def _gc_old(self):
        days = int(self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.speed_keep_days') or 30)
        self.sudo().search([('sample_time', '<', fields.Datetime.now() - timedelta(days=days))]).unlink()
