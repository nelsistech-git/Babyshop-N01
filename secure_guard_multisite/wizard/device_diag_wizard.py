# -*- coding: utf-8 -*-
from markupsafe import Markup, escape

from odoo import api, fields, models

from ..models import multisite_logic as logic

ICON = {'ok': '✔', 'info': 'ℹ', 'warn': '⚠', 'fail': '✖'}


class DeviceDiagWizard(models.TransientModel):
    _name = 'secure.guard.device.diag.wizard'
    _description = 'Connection diagnostics of one computer'

    device_id = fields.Many2one('secure.guard.device', required=True, readonly=True)
    overall = fields.Selection([('ok', 'Healthy'), ('info', 'Notes'), ('warn', 'Warnings'),
                                ('fail', 'Problems')], compute='_compute_result')
    result_html = fields.Html(compute='_compute_result', sanitize=True)

    @api.depends('device_id')
    def _compute_result(self):
        for wiz in self:
            checks = wiz.device_id.connection_diagnostics() if wiz.device_id else []
            wiz.overall = logic.overall(checks)
            rows = Markup('').join(Markup('<li><b>%s %s</b> - %s</li>') % (
                ICON.get(c['status'], '?'), escape(c['label']), escape(c['detail'])) for c in checks)
            wiz.result_html = Markup('<ul class="list-unstyled">%s</ul>') % rows
