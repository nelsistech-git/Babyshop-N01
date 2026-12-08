# -*- coding: utf-8 -*-
"""Capture endpoints, mounted at /sg/api/v1 next to the monitoring API (same transport layer, same
device-token authentication, no unauthenticated endpoint), plus the audited screenshot viewer for
logged-in reviewers."""
from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.secure_guard_license.controllers import main as license_main
from odoo.addons.secure_guard_license.controllers.main import BASE, SecureGuardLicenseController
from odoo.addons.secure_guard_monitoring.controllers.main import SecureGuardMonitorController

from ..models import capture_logic

_ROUTE = SecureGuardLicenseController._route

# A picture is up to 360 KB, base64 adds a third.
license_main.MAX_BODY_OVERRIDES[BASE + '/devices/me/screenshots'] = capture_logic.SHOT_BODY_LIMIT


class SecureGuardCaptureController(SecureGuardMonitorController):

    @http.route(BASE + '/devices/me/screenshots', methods=['POST'], **_ROUTE)
    def devices_screenshots(self, **_kw):
        return self._agent_call('screenshot')

    @http.route(BASE + '/devices/me/camera', methods=['GET'], **_ROUTE)
    def devices_camera(self, **_kw):
        return self._agent_call('camera')

    @http.route(BASE + '/devices/me/camera/respond', methods=['POST'], **_ROUTE)
    def devices_camera_respond(self, **_kw):
        return self._agent_call('camera_respond')

    @http.route(BASE + '/devices/me/camera/end', methods=['POST'], **_ROUTE)
    def devices_camera_end(self, **_kw):
        return self._agent_call('camera_end')


class SecureGuardScreenshotViewer(http.Controller):

    @http.route('/secure_guard/capture/screenshot/<int:shot_id>', type='http', auth='user',
                methods=['GET'], csrf=False)
    def view(self, shot_id, **_kw):
        shot = request.env['secure.guard.screenshot'].browse(shot_id)
        headers = [
            ('Cache-Control', 'no-store, private'), ('Pragma', 'no-cache'),
            ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
            ('Content-Security-Policy', "default-src 'none'; img-src 'self' data:; sandbox"),
            ('Content-Disposition', 'inline; filename="screenshot.jpg"'),
        ]
        try:
            if not shot.exists():
                return request.not_found()
            raw, mime = shot._open_image(ip=request.httprequest.remote_addr)
        except AccessError:
            return request.make_response('Forbidden', status=403, headers=[('Content-Type', 'text/plain')])
        return request.make_response(raw, headers=headers + [('Content-Type', mime),
                                                              ('Content-Length', str(len(raw)))])
