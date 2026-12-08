# -*- coding: utf-8 -*-
import logging

import odoo
from odoo import api, models

_logger = logging.getLogger(__name__)
_ORDER = ['low', 'medium', 'high', 'critical']


class CctvAlert(models.Model):
    _inherit = 'cctv.alert'

    @api.model_create_multi
    def create(self, vals_list):
        alerts = super().create(vals_list)
        alerts._schedule_mobile_push()
        return alerts

    def _schedule_mobile_push(self):
        """Push high/critical alerts (change with system parameter
        cctv_mobile_push.min_severity) once the creating transaction has committed,
        so a slow Firebase call can never block or roll back alert creation."""
        min_sev = self.env['ir.config_parameter'].sudo().get_param('cctv_mobile_push.min_severity', 'high')
        floor = _ORDER.index(min_sev) if min_sev in _ORDER else 2
        ids = [a.id for a in self
               if _ORDER.index(a.severity or 'medium') >= floor
               and not (a.name or '').startswith('TEST - alert channel check')]
        if not ids:
            return
        dbname = self.env.cr.dbname

        def _run():
            try:
                with odoo.registry(dbname).cursor() as cr:
                    env = api.Environment(cr, odoo.SUPERUSER_ID, {})
                    env['cctv.mobile.device']._push_alerts(ids)
            except Exception:
                _logger.exception('cctv_mobile_push: push job failed')

        self.env.cr.postcommit.add(_run)
