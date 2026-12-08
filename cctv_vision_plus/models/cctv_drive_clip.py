# -*- coding: utf-8 -*-
"""A clip stored in Odoo goes to Google Drive directly (no playback server needed)."""
import base64
import logging
from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class CctvDriveUploadClip(models.Model):
    _inherit = 'cctv.drive.upload'

    def _process(self):
        self.ensure_one()
        ev = self.event_id
        if self.kind == 'clip' and ev and ev.has_clip and ev.camera_id:
            drive = self.env['cctv.gdrive']
            try:
                data = base64.b64decode(ev._clip_holder().clip)
                folder = drive.ensure_path(self._folder_parts(ev.camera_id, 'Clips'))
                res = drive.upload_bytes(self.name, data, 'video/mp4', folder)
                self.write({'state': 'done', 'drive_file_id': res.get('id'), 'web_link': res.get('webViewLink'),
                            'size': len(data), 'uploaded_on': fields.Datetime.now(), 'error': False,
                            'attempts': self.attempts + 1})
            except Exception as exc:    # same back-off as the parent queue
                attempts = self.attempts + 1
                self.write({'state': 'failed', 'attempts': attempts, 'error': str(exc)[:1000],
                            'next_try': fields.Datetime.now() + timedelta(minutes=min(2 ** attempts, 120))})
            return
        return super()._process()
