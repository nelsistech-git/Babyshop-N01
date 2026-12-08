# -*- coding: utf-8 -*-
"""Container number recognition (ISO 6346) - gate log, check-digit validation, watchlist."""
import logging
from datetime import timedelta

from odoo import _, api, fields, models

from ..utils import iso6346

_logger = logging.getLogger(__name__)


class CctvContainerWatch(models.Model):
    """Containers (or whole owner prefixes) that must raise an alert whenever they are seen."""
    _name = 'cctv.container.watch'
    _description = 'Container Watchlist'
    _order = 'id desc'

    name = fields.Char(string='Container No. or Owner Prefix', required=True,
                       help='Full number (EITU0509780) or a 3/4-letter owner code (EITU) to watch.')
    key = fields.Char(compute='_compute_key', store=True, index=True)
    reason = fields.Char(required=True, help='Why: customs hold, damaged, stolen, wrong consignee...')
    severity = fields.Selection([('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')],
                                default='high', required=True)
    active = fields.Boolean(default=True)

    @api.depends('name')
    def _compute_key(self):
        for rec in self:
            rec.key = iso6346.normalize(rec.name)

    @api.model
    def match(self, number):
        number = iso6346.normalize(number)
        if not number:
            return self.browse()
        recs = self.sudo().search([('active', '=', True)])
        return recs.filtered(lambda w: w.key and (number == w.key or (len(w.key) <= 4 and number.startswith(w.key))))[:1]


class CctvContainerLog(models.Model):
    _name = 'cctv.container.log'
    _description = 'Container Number Recognition Log'
    _inherit = ['mail.thread']
    _order = 'event_time desc, id desc'
    _rec_name = 'container_pretty'

    camera_id = fields.Many2one('cctv.camera', required=True, ondelete='cascade', index=True)
    office_id = fields.Many2one(related='camera_id.office_id', store=True)
    event_time = fields.Datetime(default=fields.Datetime.now, required=True, index=True)
    last_seen = fields.Datetime(default=fields.Datetime.now)
    container_no = fields.Char(string='Container No.', index=True, required=True,
                               help='11 characters, e.g. EITU0509780')
    container_pretty = fields.Char(compute='_compute_parts', store=True, string='Container')
    owner_code = fields.Char(compute='_compute_parts', store=True, index=True)
    category = fields.Char(compute='_compute_parts', store=True, string='Cat.')
    serial_no = fields.Char(compute='_compute_parts', store=True, string='Serial')
    check_digit_read = fields.Char(compute='_compute_parts', store=True, string='Check (read)')
    check_digit_expected = fields.Char(compute='_compute_parts', store=True, string='Check (expected)')
    iso_valid = fields.Boolean(compute='_compute_parts', store=True, string='ISO 6346 valid')
    size_type = fields.Char(string='Size/Type Code', help='e.g. 22G1, 45G1')
    length_ft = fields.Integer(compute='_compute_size', store=True, string='Length (ft)')
    height_label = fields.Char(compute='_compute_size', store=True, string='Height')
    type_label = fields.Char(compute='_compute_size', store=True, string='Type')
    confidence = fields.Float(string='OCR Confidence (%)')
    read_status = fields.Selection([('valid', 'Read OK'), ('repaired', 'Auto-corrected'), ('invalid', 'Check digit failed')],
                                   default='valid', string='Read Quality')
    direction = fields.Selection([('in', 'Inbound'), ('out', 'Outbound'), ('unknown', 'Unknown')], default='unknown')
    truck_plate = fields.Char(string='Truck Plate')
    vehicle_log_id = fields.Many2one('cctv.vehicle.log', string='Truck Log')
    snapshot = fields.Binary(attachment=True)
    sightings = fields.Integer(default=1, help='How many times the camera re-read this container in the dedupe window.')
    watch_id = fields.Many2one('cctv.container.watch', string='Watchlist Match')
    review_state = fields.Selection([('pending', 'To review'), ('confirmed', 'Confirmed'), ('corrected', 'Corrected by user')],
                                    default='pending', tracking=True)
    note = fields.Text()
    alert_id = fields.Many2one('cctv.alert', string='Alert')
    event_id = fields.Many2one('cctv.event', string='AI Event (snapshot / clip)')
    clip_player = fields.Html(related='event_id.clip_player', sanitize=False)
    has_clip = fields.Boolean(related='event_id.has_clip')

    _sql_constraints = [('container_no_len', 'CHECK(char_length(container_no) BETWEEN 4 AND 11)',
                         'A container number has at most 11 characters.')]

    @api.depends('container_no')
    def _compute_parts(self):
        for rec in self:
            num = iso6346.normalize(rec.container_no)
            parts = iso6346.split(num)
            rec.container_pretty = iso6346.pretty(num) if parts else num
            rec.owner_code = parts['owner'] if parts else num[:3]
            rec.category = parts['category'] if parts else False
            rec.serial_no = parts['serial'] if parts else False
            rec.check_digit_read = parts['check'] if parts else False
            exp = iso6346.check_digit(num[:10]) if parts else None
            rec.check_digit_expected = str(exp) if exp is not None else False
            rec.iso_valid = iso6346.is_valid(num)

    @api.depends('size_type')
    def _compute_size(self):
        for rec in self:
            d = iso6346.decode_size_type(rec.size_type)
            rec.length_ft = d['length_ft'] or 0
            rec.height_label = d['height'] or False
            rec.type_label = d['type'] or False

    # ------------------------------------------------------------------ intake
    @api.model
    def register_container(self, camera, number, size_type=None, confidence=0.0, direction=None,
                           truck_plate=None, snapshot=None, repair=True):
        """One sighting from the AI service. Repeats of the same container on the same camera inside the
        dedupe window refresh the existing row instead of flooding the log."""
        raw = iso6346.normalize(number)
        status = 'valid' if iso6346.is_valid(raw) else 'invalid'
        if repair and status == 'invalid':
            raw, status = iso6346.repair(raw)
        size = iso6346.normalize(size_type) if size_type else False
        if size and len(size) != 4:
            size = False
        minutes = int(self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.container_dedupe_minutes') or 10)
        now = fields.Datetime.now()
        existing = self.search([('camera_id', '=', camera.id), ('container_no', '=', raw),
                                ('last_seen', '>=', now - timedelta(minutes=minutes))], limit=1)
        if existing:
            vals = {'last_seen': now, 'sightings': existing.sightings + 1}
            if confidence and confidence > (existing.confidence or 0.0):
                vals['confidence'] = confidence
                if snapshot:
                    vals['snapshot'] = snapshot
            if size and not existing.size_type:
                vals['size_type'] = size
            existing.write(vals)
            return existing
        vals = {
            'camera_id': camera.id, 'container_no': raw, 'size_type': size, 'confidence': confidence or 0.0,
            'direction': direction if direction in ('in', 'out', 'unknown') else (camera.container_direction or 'unknown'),
            'truck_plate': truck_plate or False, 'read_status': status, 'event_time': now, 'last_seen': now,
        }
        if snapshot:
            vals['snapshot'] = snapshot
        rec = self.create(vals)
        rec._link_event(camera, snapshot)
        rec._post_register(camera)
        return rec

    def _link_event(self, camera, snapshot):
        """Every new container creates an AI event so it has the same snapshot / clip / Drive / review chain."""
        self.ensure_one()
        snapshot = snapshot or camera.sudo().grab_snapshot()      # a gate record always deserves a picture
        event = self.env['cctv.event'].sudo().create({
            'camera_id': camera.id, 'detection_type': 'container',
            'behavior_type': 'container_check_failed' if self.read_status == 'invalid' else 'none',
            'confidence': self.confidence, 'snapshot': snapshot or False, 'source_service': 'cctv-vision-container'})
        self.event_id = event.id
        if snapshot and not self.snapshot:
            self.snapshot = snapshot

    def action_play_clip(self):
        self.ensure_one()
        return self.event_id.action_play_clip()

    def _post_register(self, camera):
        self.ensure_one()
        if self.truck_plate:
            plate_key = iso6346.normalize(self.truck_plate)
            vlog = self.env['cctv.vehicle.log'].sudo().search(
                [('plate_key', '=', plate_key), ('camera_id.office_id', '=', camera.office_id.id)],
                order='entry_time desc', limit=1)
            if vlog:
                self.vehicle_log_id = vlog.id
        watch = self.env['cctv.container.watch'].match(self.container_no)
        Alert = self.env['cctv.alert'].sudo()
        if watch:
            self.watch_id = watch.id
            self.alert_id = Alert.create({
                'name': _('Watch-listed container %s at %s: %s') % (self.container_pretty, camera.name, watch.reason),
                'alert_type': 'intrusion', 'severity': watch.severity, 'camera_id': camera.id,
                'office_id': camera.office_id.id}).id
        elif self.read_status == 'invalid':
            # most often a misread, occasionally a damaged/forged number: a person decides
            self.alert_id = Alert.create({
                'name': _('Container number %s failed the ISO 6346 check at %s - please verify on the snapshot')
                % (self.container_pretty, camera.name),
                'alert_type': 'ai_event', 'severity': 'low', 'camera_id': camera.id,
                'office_id': camera.office_id.id}).id

    # ------------------------------------------------------------------ user actions
    def action_confirm(self):
        self.write({'review_state': 'confirmed'})

    def write(self, vals):
        if 'container_no' in vals and vals['container_no']:
            vals = dict(vals, container_no=iso6346.normalize(vals['container_no']))
            if 'review_state' not in vals:
                vals['review_state'] = 'corrected'
            if 'read_status' not in vals:
                vals['read_status'] = 'valid' if iso6346.is_valid(vals['container_no']) else 'invalid'
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('container_no'):
                vals['container_no'] = iso6346.normalize(vals['container_no'])
        return super().create(vals_list)
