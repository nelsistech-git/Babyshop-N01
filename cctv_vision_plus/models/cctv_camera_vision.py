# -*- coding: utf-8 -*-
"""New AI capability switches on the camera (shown in the camera form, sent to the AI service)."""
import json

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_VISION_FLAGS = [
    ('ai_container_recognition', 'Container No.'),
    ('ai_red_light_detection', 'Red-light'),
    ('ai_vehicle_brand', 'Vehicle Brand'),
    ('ai_parking_occupancy', 'Parking'),
    ('ai_meter_reading', 'Meter OCR'),
    ('ai_speed_estimation', 'Speed'),
    ('ai_table_monitoring', 'Tables'),
    ('ai_workstation_monitoring', 'Desks'),
]


class CctvCameraVision(models.Model):
    _inherit = 'cctv.camera'

    ai_container_recognition = fields.Boolean(
        string='AI Container Number Recognition',
        help='Reads the ISO 6346 container number (owner, serial, check digit, size/type) of containers '
             'passing this camera (port / ICD / bonded-warehouse gate).')
    ai_red_light_detection = fields.Boolean(
        string='AI Red-light / Traffic Violation Detection',
        help='Detects vehicles crossing the stop line on red, wrong-way driving and riders without helmet.')
    ai_vehicle_brand = fields.Boolean(string='AI Vehicle Brand Recognition',
                                      help='Adds make (Toyota, Suzuki, ...) to every plate read.')
    ai_parking_occupancy = fields.Boolean(
        string='AI Parking Occupancy',
        help='Counts free / occupied bays in the camera view (for overhead or gate cameras).')
    ai_meter_reading = fields.Boolean(
        string='AI Meter Reading (water / gas / electric)',
        help='Reads the digit drums of a meter in view and pushes the reading to Meters.')
    ai_speed_estimation = fields.Boolean(
        string='AI Vehicle Speed Estimation',
        help='Tracks vehicles and estimates km/h with a perspective (bird-eye) calibration. Needs "speed_calibration" in Vision Zones.')
    speed_limit_kph = fields.Float(string='Speed Limit (km/h)', default=80.0,
                                   help='Vehicles above this (plus the grace set in system parameter '
                                        'cctv_vision_plus.speed_grace_kph) create a Speeding violation.')
    ai_table_monitoring = fields.Boolean(
        string='AI Table Monitoring (restaurant / canteen)',
        help='Free / occupied / needs-cleaning status and timers per table. Needs "tables" in Vision Zones.')
    table_cleaning_required = fields.Boolean(
        string='Tables Need Cleaning After Guests Leave', default=True,
        help='A table goes to "Needs cleaning" when guests leave, and back to Free only when staff mark it cleaned.')
    ai_workstation_monitoring = fields.Boolean(
        string='AI Workstation Status (working / absent / phone)',
        help='Per-desk status board and history. Needs "workstations" in Vision Zones.')
    vision_zone_json = fields.Text(
        string='Vision Zones (JSON)',
        help='Per-camera geometry for the new analytics, in AI-frame pixels. Example:\n'
             '{"stop_line": [[100,300],[540,300]], "signal_roi": [600,20,40,90],\n'
             ' "container_roi": [[80,60],[560,60],[560,340],[80,340]],\n'
             ' "parking_slots": [[[10,10],[60,10],[60,50],[10,50]]],\n'
             ' "meter_roi": [120,80,260,60], "meter_digits": 8,\n'
             ' "speed_calibration": {"src": [[300,200],[420,200],[600,340],[100,340]], "road_width_m": 7.5, "road_length_m": 40},\n'
             ' "tables": [{"code": "T01", "polygon": [[10,10],[90,10],[90,70],[10,70]], "seats": 4}],\n'
             ' "workstations": [{"code": "D01", "polygon": [[10,10],[90,10],[90,70],[10,70]]}]}')
    container_direction = fields.Selection(
        [('in', 'Inbound gate'), ('out', 'Outbound gate'), ('unknown', 'Not set')],
        default='unknown', string='Container Gate Direction')

    @api.constrains('vision_zone_json')
    def _check_vision_zone_json(self):
        for rec in self:
            if rec.vision_zone_json:
                try:
                    if not isinstance(json.loads(rec.vision_zone_json), dict):
                        raise ValueError
                except ValueError:
                    raise ValidationError(_('Vision Zones must be a valid JSON object, e.g. {"stop_line": [[0,300],[640,300]]}.'))

    @api.depends('ai_container_recognition', 'ai_red_light_detection', 'ai_vehicle_brand',
                 'ai_parking_occupancy', 'ai_meter_reading', 'ai_speed_estimation', 'ai_table_monitoring',
                 'ai_workstation_monitoring')
    def _compute_ai_capability_labels(self):
        super()._compute_ai_capability_labels()
        for rec in self:
            extra = [label for f, label in _VISION_FLAGS if rec[f]]
            if extra:
                labels = ([rec.ai_capability_labels] if rec.ai_capability_labels else []) + extra
                rec.ai_capability_labels = ' · '.join(labels)
                rec.ai_active = True
