# -*- coding: utf-8 -*-
"""Make / colour on the ANPR vehicle log (the 'LPR - Brand' view of the reel)."""
from odoo import fields, models


class CctvVehicleLogBrand(models.Model):
    _inherit = 'cctv.vehicle.log'

    vehicle_brand = fields.Char(string='Make', index=True, help='e.g. Toyota, Suzuki, Hyundai (from the AI brand classifier)')
    vehicle_model = fields.Char(string='Model')
    vehicle_color = fields.Char(string='Colour')
    brand_confidence = fields.Float(string='Brand Confidence (%)')
    plate_confidence = fields.Float(string='Plate Confidence (%)')
    plate_snapshot = fields.Binary(string='Plate Crop', attachment=True)

    event_ids = fields.One2many('cctv.event', 'vehicle_log_id', string='AI Events')
