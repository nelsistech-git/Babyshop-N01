# -*- coding: utf-8 -*-
"""Connection history is fed by the EXISTING authenticated services (no new trust path):
the agent's heartbeat/me/register calls and the browser sign-in. A failure here must never
break a heartbeat or a sign-in, so each hook runs in a savepoint and only logs."""
import logging

from odoo import api, models

from . import multisite_logic as logic
from odoo.addons.secure_guard_license.models.rpc_guard import service_only

_logger = logging.getLogger(__name__)


@service_only
class DeviceService(models.AbstractModel):
    _inherit = 'secure.guard.device.service'

    def _touch(self, device, ip, app_version=None):
        super()._touch(device, ip, app_version)
        try:
            with self.env.cr.savepoint():
                self.env['secure.guard.connection']._observe(
                    device.license_device_id, 'agent', ip, device=device,
                    local_ips=self.env.context.get('sg_local_ips'))
        except Exception:  # noqa: BLE001 - history is best effort, the heartbeat is not
            _logger.warning('Secure Guard: could not record connection for device %s', device.id,
                            exc_info=True)

    def heartbeat(self, company, activation, body, ip):
        local = logic.sanitize_local_ips((body or {}).get('local_ips'))
        return super(DeviceService, self.with_context(sg_local_ips=local)).heartbeat(
            company, activation, body, ip)


class BrowserSession(models.Model):
    _inherit = 'secure.guard.browser.session'

    @api.model_create_multi
    def create(self, vals_list):
        sessions = super().create(vals_list)
        for sess in sessions:
            self._sg_observe(sess)
        return sessions

    def write(self, vals):
        res = super().write(vals)
        if 'last_seen_at' in vals and not self.env.context.get('sg_no_observe'):
            for sess in self:
                if sess.state == 'active':
                    self._sg_observe(sess)
        return res

    @api.model
    def _sg_observe(self, sess):
        try:
            with self.env.cr.savepoint():
                self.env['secure.guard.connection']._observe(
                    sess.sudo().device_id, 'browser', sess.public_ip)
        except Exception:  # noqa: BLE001
            _logger.warning('Secure Guard: could not record browser connection', exc_info=True)
