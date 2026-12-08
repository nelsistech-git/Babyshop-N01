# -*- coding: utf-8 -*-
"""Monitoring endpoints, mounted at /sg/api/v1 next to the device API (same transport layer,
same device-token authentication, no unauthenticated endpoint)."""
from odoo import http

from odoo.addons.secure_guard_device.controllers.main import SecureGuardDeviceController
from odoo.addons.secure_guard_license.controllers import main as license_main
from odoo.addons.secure_guard_license.controllers.main import BASE, SecureGuardLicenseController

_ROUTE = SecureGuardLicenseController._route

# A full batch is 200 events (about 40 KB of JSON). The licence API's 16 KB default would answer
# HTTP 413 and the agent's offline queue would never drain (found in Phase 08).
license_main.MAX_BODY_OVERRIDES[BASE + '/devices/me/events'] = 256 * 1024


class SecureGuardMonitorController(SecureGuardDeviceController):

    @http.route(BASE + '/devices/me/notice', methods=['GET'], **_ROUTE)
    def devices_notice(self, **_kw):
        return self._agent_call('notice')

    @http.route(BASE + '/devices/me/notice/ack', methods=['POST'], **_ROUTE)
    def devices_notice_ack(self, **_kw):
        return self._agent_call('notice_ack')

    @http.route(BASE + '/devices/me/events', methods=['POST'], **_ROUTE)
    def devices_events(self, **_kw):
        return self._agent_call('events')
