# -*- coding: utf-8 -*-
import json

from odoo import api, models


class CctvAiConfigVision(models.AbstractModel):
    _inherit = 'cctv.ai.config'

    @api.model
    def _camera_config(self, cam, fw, fh):
        cfg = super()._camera_config(cam, fw, fh)
        if cfg is None:
            return None
        zones = {}
        if cam.vision_zone_json:
            try:
                zones = json.loads(cam.vision_zone_json)
            except ValueError:
                zones = {}
        if cam.ai_container_recognition:
            cfg['container_recognition'] = {
                'enabled': True, 'roi': zones.get('container_roi'), 'direction': cam.container_direction or 'unknown',
                'min_votes': int(self._p('vision_container_min_votes', 3)), 'dedupe_minutes': int(self._p('vision_container_dedupe', 10))}
            cfg['detect_vehicle'] = True
        if cam.ai_red_light_detection:
            cfg['red_light'] = {'enabled': True, 'stop_line': zones.get('stop_line'), 'signal_roi': zones.get('signal_roi'),
                                'grace_seconds': float(self._p('vision_red_grace', 1.0)),
                                'detect_no_helmet': True, 'detect_wrong_way': bool(zones.get('wrong_way_vector'))}
            cfg['detect_vehicle'] = True
            cfg['detect_vehicle_plate'] = True
        if cam.ai_vehicle_brand:
            cfg['vehicle_brand'] = {'enabled': True, 'min_confidence': float(self._p('vision_brand_conf', 0.5))}
            cfg['detect_vehicle'] = True
            cfg['detect_vehicle_plate'] = True
        if cam.ai_parking_occupancy:
            cfg['parking'] = {'enabled': True, 'slots': zones.get('parking_slots') or [], 'push_interval_seconds': 60}
        if cam.ai_meter_reading:
            meters = self.env['cctv.meter'].sudo().search([('camera_id', '=', cam.id), ('active', '=', True)], limit=1)
            cfg['meter_reading'] = {'enabled': True, 'meter_code': meters.code or False, 'roi': zones.get('meter_roi'),
                                    'digits': int(zones.get('meter_digits') or 8), 'decimals': meters.decimals or 3,
                                    'vote_frames': 30, 'push_interval_seconds': 3600}
        if cam.ai_speed_estimation:
            get = self.env['ir.config_parameter'].sudo().get_param
            cfg['speed'] = {'enabled': True, 'calibration': zones.get('speed_calibration'),
                            'limit_kph': cam.speed_limit_kph or 80.0, 'push_interval_seconds': 5,
                            'bands': [float(get('cctv_vision_plus.speed_band_low') or 60), float(get('cctv_vision_plus.speed_band_high') or 100)]}
            cfg['detect_vehicle'] = True
        if cam.ai_table_monitoring:
            cfg['tables'] = {'enabled': True, 'tables': zones.get('tables') or [],
                             'occupied_after_seconds': 20, 'free_after_seconds': 45, 'push_interval_seconds': 5}
            cfg['detect_human'] = True
        if cam.ai_workstation_monitoring:
            cfg['workstations'] = {'enabled': True, 'desks': zones.get('workstations') or [],
                                   'absent_after_seconds': 30, 'push_interval_seconds': 5}
            cfg['detect_human'] = True
        return cfg
