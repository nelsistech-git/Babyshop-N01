# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.addons.cctv_management.models.cctv_event import CctvEvent


class CctvEventVision(models.Model):
    _inherit = 'cctv.event'

    detection_type = fields.Selection(selection_add=[('container', 'Container'), ('meter', 'Meter')],
                                      ondelete={'container': 'cascade', 'meter': 'cascade'})
    behavior_type = fields.Selection(selection_add=[
        ('red_light_running', 'Red-light Running'), ('illegal_parking', 'Illegal Parking'),
        ('container_check_failed', 'Container No. Check Failed'), ('parking_full', 'Parking Full'),
        ('speeding', 'Speeding'), ('table_not_cleaned', 'Table Not Cleaned'), ('table_long_stay', 'Table Long Stay'),
    ], ondelete={'red_light_running': 'set default', 'illegal_parking': 'set default',
                 'container_check_failed': 'set default', 'parking_full': 'set default',
                 'speeding': 'set default', 'table_not_cleaned': 'set default', 'table_long_stay': 'set default'})

    # alert on the new traffic behaviours (the parent set is reused so nothing already alerting is lost)
    _ALERT_BEHAVIORS = CctvEvent._ALERT_BEHAVIORS | {'red_light_running', 'illegal_parking', 'wrong_direction', 'speeding'}
    _LOW_SEVERITY_BEHAVIORS = CctvEvent._LOW_SEVERITY_BEHAVIORS | {'illegal_parking', 'container_check_failed', 'parking_full', 'table_not_cleaned', 'table_long_stay'}
