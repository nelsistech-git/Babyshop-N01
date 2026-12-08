# -*- coding: utf-8 -*-
"""Server-side snapshot grab, used when the AI service sends an event without a picture."""
import base64
import logging
import shutil
import subprocess
import time

import requests
from requests.auth import HTTPBasicAuth, HTTPDigestAuth

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)
_LAST_GRAB = {}          # camera id -> monotonic time (one grab per camera every few seconds)


def _is_jpeg(data):
    return bool(data) and data[:2] == b'\xff\xd8'


class CctvCameraSnapshot(models.Model):
    _inherit = 'cctv.camera'

    snapshot_url = fields.Char(
        string='Snapshot URL',
        help='HTTP address that returns ONE JPEG. {ip} {port} {user} {pass} are replaced. Examples:\n'
             'Hikvision  http://{ip}/ISAPI/Streaming/channels/101/picture\n'
             'Dahua      http://{ip}/cgi-bin/snapshot.cgi?channel=1\n'
             'go2rtc     http://127.0.0.1:1984/api/frame.jpeg?src=cam01\n'
             'Leave empty to take one frame from the RTSP stream with ffmpeg (ffmpeg must be on the Odoo server).')

    def _snapshot_http(self, timeout=4):
        self.ensure_one()
        cam = self.sudo()
        url = (cam.snapshot_url or '').format(ip=cam.ip_address or '', port=cam.port or '', user=cam.username or '',
                                              **{'pass': cam.password or ''})
        from odoo.addons.cctv_management.utils.net_safety import url_scheme_ok, HTTP_SCHEMES
        if not url_scheme_ok(url, HTTP_SCHEMES):
            raise UserError(_('Snapshot URL must start with http:// or https://'))
        auth_variants = [None]
        if cam.username:
            auth_variants = [HTTPDigestAuth(cam.username, cam.password or ''), HTTPBasicAuth(cam.username, cam.password or '')]
        last = None
        for auth in auth_variants:
            try:
                r = requests.get(url, auth=auth, timeout=timeout)
            except requests.RequestException as exc:
                last = str(exc)
                continue
            if r.status_code == 200 and _is_jpeg(r.content):
                return r.content
            last = 'HTTP %s %s' % (r.status_code, (r.headers.get('Content-Type') or ''))
        raise UserError(_('Snapshot URL failed: %s') % last)

    def _snapshot_ffmpeg(self, timeout=10):
        self.ensure_one()
        if not shutil.which('ffmpeg'):
            raise UserError(_('ffmpeg is not installed on the Odoo server and no Snapshot URL is set on camera %s.')
                            % self.display_name)
        rtsp = self._effective_rtsp_url()
        if not rtsp:
            raise UserError(_('Camera %s has no RTSP URL / IP.') % self.display_name)
        proc = subprocess.run(['ffmpeg', '-loglevel', 'error', '-rtsp_transport', 'tcp', '-i', rtsp, '-frames:v', '1',
                               '-f', 'image2pipe', '-vcodec', 'mjpeg', '-'], capture_output=True, timeout=timeout)
        if proc.returncode != 0 or not _is_jpeg(proc.stdout):
            raise UserError(_('ffmpeg could not read a frame: %s') % proc.stderr.decode(errors='ignore')[:200])
        return proc.stdout

    def grab_snapshot(self, throttle=5):
        """Returns base64 JPEG or False. Never raises (used inside event intake)."""
        self.ensure_one()
        now = time.monotonic()
        if throttle and now - _LAST_GRAB.get(self.id, 0) < throttle:
            return False
        _LAST_GRAB[self.id] = now
        try:
            data = self._snapshot_http() if self.sudo().snapshot_url else self._snapshot_ffmpeg()
            return base64.b64encode(data)
        except (UserError, subprocess.SubprocessError, OSError) as exc:
            _logger.warning('snapshot grab failed for %s: %s', self.display_name, exc)
            return False

    def action_test_snapshot(self):
        """Button on the camera form: proves the snapshot route works before an event needs it."""
        self.ensure_one()
        data = self._snapshot_http() if self.sudo().snapshot_url else self._snapshot_ffmpeg()
        self.env['ir.attachment'].create({'name': 'snapshot_test_%s.jpg' % self.camera_code, 'datas': base64.b64encode(data),
                                          'res_model': 'cctv.camera', 'res_id': self.id, 'mimetype': 'image/jpeg'})
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('Snapshot OK'), 'type': 'success', 'sticky': False,
                           'message': _('Got a %s KB frame from %s (saved as an attachment on the camera).')
                           % (len(data) // 1024, self.display_name)}}
