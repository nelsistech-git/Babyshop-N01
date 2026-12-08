# -*- coding: utf-8 -*-
from odoo import fields, models


class SecureGuardDeviceLog(models.Model):
    _inherit = 'secure.guard.device.log'

    event = fields.Selection(selection_add=[
        ('monitoring_changed', 'Monitoring categories changed'),
        ('notice_acknowledged', 'Monitoring notice acknowledged'),
        ('events_refused', 'Activity events refused: category not permitted'),
    ], ondelete={'monitoring_changed': 'cascade', 'notice_acknowledged': 'cascade',
                 'events_refused': 'cascade'})
