# -*- coding: utf-8 -*-
"""Snapshot + video clip on AI events: automatic snapshot fallback, stored clip, inline player."""
import base64
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class CctvEventMedia(models.Model):
    _inherit = 'cctv.event'

    clip = fields.Binary(string='Video Clip', attachment=True, copy=False,
                         help='MP4 (H.264) pushed by the AI service to /cctv/api/event_clip, or with the event.')
    clip_filename = fields.Char(compute='_compute_clip_filename')
    has_clip = fields.Boolean(string='Clip stored', index=True, copy=False)
    clip_event_id = fields.Many2one('cctv.event', string='Clip shared from', copy=False, ondelete='set null',
                                    help='Events of one camera within a few seconds share a single recorded clip.')
    clip_source = fields.Selection([('ai', 'Pushed by the AI service'), ('odoo', 'Recorded by Odoo'), ('shared', 'Shared with a nearby event')],
                                   copy=False, string='Clip Source')
    clip_job_state = fields.Char(compute='_compute_clip_job_state')
    snapshot_source = fields.Selection([('ai', 'AI service'), ('camera', 'Grabbed from camera by Odoo')],
                                       copy=False, string='Snapshot Source')
    clip_player = fields.Html(compute='_compute_clip_player', sanitize=False, string='Clip Player')
    media_status = fields.Text(compute='_compute_media_status', string='Media Status')

    def _compute_clip_job_state(self):
        jobs = self.env['cctv.event.clip.job'].sudo().search([('event_id', 'in', self.ids)])
        by_event = {j.event_id.id: j for j in jobs}
        for rec in self:
            j = by_event.get(rec.id)
            rec.clip_job_state = ('%s%s' % (j.state, (': %s' % j.error) if j.error else '')) if j else False

    def _compute_clip_filename(self):
        for rec in self:
            rec.clip_filename = 'event_%s.mp4' % rec.id

    def _compute_clip_player(self):
        for rec in self:
            rec.clip_player = ('<video controls preload="metadata" style="max-width:100%%;max-height:360px" '
                               'src="/cctv/event/%s/clip"></video>' % rec.id) if rec.has_clip else False

    def _compute_media_status(self):
        for rec in self:
            lines = []
            if rec.snapshot:
                lines.append(_('Snapshot: yes (%s).') % dict(rec._fields['snapshot_source'].selection).get(
                    rec.snapshot_source, _('from the AI service')))
            else:
                cam = rec.camera_id.sudo()
                lines.append(_('Snapshot: MISSING. The AI service sent no "snapshot_base64" and Odoo could not grab one. '
                               'Fix: set a Snapshot URL on camera %s (button "Test Snapshot"), or install ffmpeg on the Odoo '
                               'server, or make the AI service send snapshot_base64.') % cam.display_name)
            if rec.has_clip:
                lines.append(_('Clip: stored in Odoo (%s).') % dict(rec._fields['clip_source'].selection).get(rec.clip_source, _('available')))
            elif rec.drive_clip_link:
                lines.append(_('Clip: on Google Drive.'))
            elif rec.playback_url:
                lines.append(_('Clip: from the recording playback server (only works once the recording has finished).'))
            elif rec.clip_job_state:
                lines.append(_('Clip: recording job %s.') % rec.clip_job_state)
            else:
                lines.append(_('Clip: MISSING. No clip was pushed to /cctv/api/event_clip and no playback server is set. '
                               'Fix: CCTV > Configuration > Settings > "Recording playback server URL" (MediaMTX), or let the AI '
                               'service push the clip (ai_service_plugins/clip_buffer.py).'))
            rec.media_status = '\n'.join(lines)

    # ------------------------------------------------------------------ intake
    @api.model_create_multi
    def create(self, vals_list):
        """Runs BEFORE the Drive hook of cctv_management, so a grabbed snapshot is also uploaded to Drive."""
        param = self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.auto_snapshot', 'True')
        Camera = self.env['cctv.camera'].sudo()
        for vals in vals_list:
            if vals.get('clip'):
                vals['has_clip'] = True
            if vals.get('snapshot'):
                vals.setdefault('snapshot_source', 'ai')
                continue
            flagged = vals.get('behavior_type', 'none') != 'none' or vals.get('detection_type') in ('fire', 'smoke', 'tamper')
            if param == 'True' and flagged and vals.get('camera_id'):
                grabbed = Camera.browse(vals['camera_id']).grab_snapshot()
                if grabbed:
                    vals['snapshot'] = grabbed
                    vals['snapshot_source'] = 'camera'
        events = super().create(vals_list)
        Job = self.env['cctv.event.clip.job']
        for ev in events:
            if not ev.has_clip:
                Job.enqueue(ev)          # every event gets a clip (post-event footage); a pushed clip replaces it later
        return events

    def set_clip(self, data_b64, source='ai'):
        """Attach a clip (base64 mp4) to an event."""
        self.ensure_one()
        raw = base64.b64decode(data_b64)
        if len(raw) < 1024 or raw[4:8] != b'ftyp':
            raise UserError(_('The clip is not an MP4 file (ftyp header missing).'))
        self.write({'clip': base64.b64encode(raw), 'has_clip': True, 'clip_source': source, 'clip_event_id': False})
        return True

    def _clip_holder(self):
        """The event whose binary holds the video (itself, or the one it shares with)."""
        self.ensure_one()
        return self.clip_event_id if (self.clip_event_id and self.clip_event_id.clip) else self

    # ------------------------------------------------------------------ buttons
    def action_play_clip(self):
        """Best available clip: stored -> Drive -> playback server."""
        self.ensure_one()
        if self.has_clip:
            url = '/cctv/event/%s/clip' % self.id
        elif self.drive_clip_link:
            url = self.drive_clip_link
        elif self.playback_url:
            url = self.playback_url
        else:
            raise UserError(self.media_status)
        return {'type': 'ir.actions.act_url', 'url': url, 'target': 'new'}

    def action_capture_snapshot(self):
        """Grab a frame from the camera now (only meaningful for a live/recent event)."""
        self.ensure_one()
        data = self.camera_id.sudo().grab_snapshot(throttle=0)
        if not data:
            raise UserError(self.media_status)
        self.write({'snapshot': data, 'snapshot_source': 'camera'})
        return True
