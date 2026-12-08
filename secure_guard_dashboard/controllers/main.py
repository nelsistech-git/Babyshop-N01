# -*- coding: utf-8 -*-
import logging

from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.http import content_disposition, request

from ..models import dashboard_logic as dl

_logger = logging.getLogger(__name__)


class SecureGuardDashboardExport(http.Controller):
    """CSV download of what the dashboard shows. GET only (a download link); it changes
    nothing. The session cookie authenticates the user, and the service applies that user's
    record rules, so a person can only ever download rows he or she could already see."""

    @http.route('/sg/dashboard/export/<string:kind>', type='http', auth='user', methods=['GET'])
    def export(self, kind, filters='', table='', **_kw):
        service = request.env['secure.guard.dashboard']
        try:
            data, name, _rows = service.export_csv(
                kind, dl.parse_filters_json(filters), dl.parse_filters_json(table))
        except AccessError:
            return request.make_response('Forbidden', status=403,
                                        headers=[('Content-Type', 'text/plain; charset=utf-8')])
        except UserError as exc:
            return request.make_response(str(exc), status=400,
                                        headers=[('Content-Type', 'text/plain; charset=utf-8')])
        return request.make_response(data, headers=[
            ('Content-Type', 'text/csv; charset=utf-8'),
            ('Content-Disposition', content_disposition(name)),
            ('Cache-Control', 'no-store'),
            ('X-Content-Type-Options', 'nosniff'),
        ])
