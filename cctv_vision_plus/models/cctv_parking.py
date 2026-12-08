# -*- coding: utf-8 -*-
from odoo import api, fields, models, _


class CctvParkingStatus(models.Model):
    """Occupancy reading of one parking camera (the AI service pushes one every 30-60 s)."""
    _name = 'cctv.parking.status'
    _description = 'Parking Occupancy Reading'
    _order = 'reading_time desc, id desc'

    camera_id = fields.Many2one('cctv.camera', required=True, ondelete='cascade', index=True)
    office_id = fields.Many2one(related='camera_id.office_id', store=True)
    reading_time = fields.Datetime(default=fields.Datetime.now, required=True, index=True)
    total_slots = fields.Integer(required=True)
    occupied_slots = fields.Integer(required=True)
    free_slots = fields.Integer(compute='_compute_free', store=True)
    occupancy_pct = fields.Float(compute='_compute_free', store=True, string='Occupancy (%)')
    slot_states = fields.Text(help='JSON {"A1": true, ...} true = occupied (optional, for the slot map)')
    snapshot = fields.Binary(attachment=True)
    is_full = fields.Boolean(compute='_compute_free', store=True)

    @api.depends('total_slots', 'occupied_slots')
    def _compute_free(self):
        full_at = float(self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.parking_full_pct') or 95)
        for rec in self:
            occ = min(rec.occupied_slots, rec.total_slots) if rec.total_slots else rec.occupied_slots
            rec.free_slots = max(rec.total_slots - occ, 0)
            rec.occupancy_pct = (occ * 100.0 / rec.total_slots) if rec.total_slots else 0.0
            rec.is_full = bool(rec.total_slots) and rec.occupancy_pct >= full_at

    @api.model
    def register_reading(self, camera, total, occupied, slot_states=None, snapshot=None):
        prev = self.search([('camera_id', '=', camera.id)], limit=1)
        rec = self.create({'camera_id': camera.id, 'total_slots': total, 'occupied_slots': occupied,
                           'slot_states': slot_states or False, 'snapshot': snapshot or False})
        if rec.is_full and not (prev and prev.is_full):     # alert on the transition only
            self.env['cctv.alert'].sudo().create({
                'name': _('Parking full at %s (%s/%s bays)') % (camera.name, rec.occupied_slots, rec.total_slots),
                'alert_type': 'other', 'severity': 'low', 'camera_id': camera.id, 'office_id': camera.office_id.id})
        return rec

    @api.model
    def _gc_old(self):
        """Cron: readings arrive every minute - keep 30 days."""
        from datetime import timedelta
        self.sudo().search([('reading_time', '<', fields.Datetime.now() - timedelta(days=30))]).unlink()
