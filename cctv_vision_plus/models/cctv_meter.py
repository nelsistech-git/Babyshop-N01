# -*- coding: utf-8 -*-
"""Meter reading by camera (water / gas / electricity drum counters)."""
from odoo import _, api, fields, models


class CctvMeter(models.Model):
    _name = 'cctv.meter'
    _description = 'Camera-read Meter'
    _inherit = ['mail.thread']

    name = fields.Char(required=True)
    code = fields.Char(string='Meter Code', required=True, index=True,
                       help='The id the AI service sends with each reading, e.g. WM-01')
    meter_type = fields.Selection([('water', 'Water'), ('gas', 'Gas'), ('electric', 'Electricity'), ('other', 'Other')],
                                  default='water', required=True)
    camera_id = fields.Many2one('cctv.camera', string='Camera', ondelete='set null')
    office_id = fields.Many2one('cctv.office', string='Site')
    unit = fields.Char(default='m³')
    decimals = fields.Integer(default=3, help='Digits after the decimal point on the dial (red drums).')
    max_daily_use = fields.Float(string='Alert above (units/day)', help='0 = no limit')
    last_value = fields.Float(compute='_compute_last', digits=(16, 3))
    last_time = fields.Datetime(compute='_compute_last')
    reading_ids = fields.One2many('cctv.meter.reading', 'meter_id')
    active = fields.Boolean(default=True)

    _sql_constraints = [('code_uniq', 'unique(code)', 'Meter code must be unique.')]

    def _compute_last(self):
        for rec in self:
            last = rec.reading_ids.filtered(lambda r: r.state != 'rejected')[:1]
            rec.last_value = last.value if last else 0.0
            rec.last_time = last.reading_time if last else False


class CctvMeterReading(models.Model):
    _name = 'cctv.meter.reading'
    _description = 'Meter Reading'
    _order = 'reading_time desc, id desc'

    meter_id = fields.Many2one('cctv.meter', required=True, ondelete='cascade', index=True)
    reading_time = fields.Datetime(default=fields.Datetime.now, required=True, index=True)
    value = fields.Float(required=True, digits=(16, 3))
    raw_text = fields.Char(string='Digits as read', help='e.g. 00270079')
    confidence = fields.Float(string='Vote agreement (%)', help='Share of frames that agreed on this value')
    delta = fields.Float(compute='_compute_delta', store=True, digits=(16, 3), string='Consumption since previous')
    state = fields.Selection([('ok', 'OK'), ('suspect', 'Suspect (needs review)'), ('rejected', 'Rejected')],
                             default='ok', index=True)
    reason = fields.Char()
    snapshot = fields.Binary(attachment=True)

    @api.depends('meter_id', 'value', 'reading_time')
    def _compute_delta(self):
        for rec in self:
            prev = self.search([('meter_id', '=', rec.meter_id.id), ('reading_time', '<', rec.reading_time),
                                ('state', '!=', 'rejected'), ('id', '!=', rec.id or 0)], limit=1)
            rec.delta = rec.value - prev.value if prev else 0.0

    @api.model
    def register_reading(self, meter, value, raw_text=None, confidence=0.0, snapshot=None, when=None):
        """Sanity checks: a meter never runs backwards, and a huge jump is almost always a misread drum."""
        state, reason = 'ok', False
        prev = self.search([('meter_id', '=', meter.id), ('state', '!=', 'rejected')], limit=1)
        if prev:
            diff = value - prev.value
            if diff < 0:
                state, reason = 'suspect', _('Reading went backwards (%s -> %s)') % (prev.value, value)
            elif meter.max_daily_use and diff > meter.max_daily_use * 2:
                state, reason = 'suspect', _('Jump of %s %s since the last reading') % (round(diff, 3), meter.unit or '')
        vals = {'meter_id': meter.id, 'value': value, 'raw_text': raw_text, 'confidence': confidence,
                'state': state, 'reason': reason, 'snapshot': snapshot or False}
        if when:
            vals['reading_time'] = when
        rec = self.create(vals)
        if state == 'suspect':
            cam = meter.camera_id
            self.env['cctv.alert'].sudo().create({
                'name': _('Meter %s: %s') % (meter.name, reason), 'alert_type': 'other', 'severity': 'low',
                'camera_id': cam.id or False, 'office_id': (meter.office_id or cam.office_id).id or False})
        return rec

    def action_accept(self):
        self.write({'state': 'ok', 'reason': False})

    def action_reject(self):
        self.write({'state': 'rejected'})
