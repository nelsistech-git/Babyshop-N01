# -*- coding: utf-8 -*-
"""Settings page for the Vision AI pack (every value is also a plain system parameter)."""
from odoo import fields, models

_ONOFF = [('True', 'On'), ('False', 'Off')]


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # on/off switches are stored as the strings 'True' / 'False' on purpose: an unticked checkbox would delete the parameter
    # and the code would fall back to its default (On).
    cctv_vp_auto_snapshot = fields.Selection(_ONOFF, string='Grab a snapshot when the AI sends none', default='True',
                                             config_parameter='cctv_vision_plus.auto_snapshot')
    cctv_vp_auto_clip = fields.Selection(_ONOFF, string='Record a video clip for flagged events', default='True',
                                         config_parameter='cctv_vision_plus.auto_clip')
    cctv_vp_clip_all_events = fields.Selection(_ONOFF, string='...also for plain green detections (heavy)', default='False',
                                               config_parameter='cctv_vision_plus.clip_all_events')
    cctv_vp_clip_seconds = fields.Integer(string='Clip length (seconds)', default=12,
                                          config_parameter='cctv_vision_plus.clip_seconds')
    cctv_vp_clip_gap = fields.Integer(string='Events of one camera within N seconds share a clip', default=20,
                                      config_parameter='cctv_vision_plus.clip_gap_seconds')
    cctv_vp_clip_parallel = fields.Integer(string='Recordings at the same time', default=4,
                                           config_parameter='cctv_vision_plus.clip_parallel')
    cctv_vp_incident_assignee = fields.Many2one('res.users', string='Responder for high / critical incidents',
                                                config_parameter='cctv_vision_plus.incident_assignee')
    cctv_vp_escalate_minutes = fields.Integer(string='Escalate unacknowledged critical incidents after (min)', default=5,
                                              config_parameter='cctv_vision_plus.escalate_after_minutes')
    cctv_vp_speed_grace = fields.Float(string='Speeding grace (km/h over the limit)', default=0.0,
                                       config_parameter='cctv_vision_plus.speed_grace_kph')
    cctv_vp_speed_low = fields.Integer(string='Speed band: yellow from (km/h)', default=60,
                                       config_parameter='cctv_vision_plus.speed_band_low')
    cctv_vp_speed_high = fields.Integer(string='Speed band: red above (km/h)', default=100,
                                        config_parameter='cctv_vision_plus.speed_band_high')
    cctv_vp_table_clean = fields.Integer(string='Alert when a table stays uncleaned (min)', default=5,
                                         config_parameter='cctv_vision_plus.table_clean_alert_minutes')
    cctv_vp_table_stay = fields.Integer(string='Alert for a table occupied longer than (min)', default=90,
                                        config_parameter='cctv_vision_plus.table_long_stay_minutes')
    cctv_vp_desk_absent = fields.Integer(string='Desk absent for (min) raises an event', default=10,
                                         config_parameter='cctv_vision_plus.desk_absent_minutes')
    cctv_vp_desk_phone = fields.Integer(string='Phone use for (min) raises an event', default=3,
                                        config_parameter='cctv_vision_plus.desk_phone_minutes')
    cctv_vp_desk_idle = fields.Integer(string='Idle at the desk for (min) raises an event', default=15,
                                       config_parameter='cctv_vision_plus.desk_idle_minutes')
    cctv_vp_container_dedupe = fields.Integer(string='Same container re-read within (min) is one entry', default=10,
                                              config_parameter='cctv_vision_plus.container_dedupe_minutes')
    cctv_vp_parking_full = fields.Integer(string='Parking "full" at (%)', default=95,
                                          config_parameter='cctv_vision_plus.parking_full_pct')
    cctv_vp_incident_merge = fields.Integer(string='Detections of the same kind on one camera join one incident for (min)', default=30,
                                            config_parameter='cctv_vision_plus.incident_merge_minutes')
