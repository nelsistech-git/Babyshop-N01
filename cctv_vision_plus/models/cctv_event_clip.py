# -*- coding: utf-8 -*-
"""Automatic video clip for EVERY event (post-event footage recorded by Odoo with ffmpeg from the camera RTSP stream).

Best quality is still a clip pushed by the AI service (it has the frames BEFORE the event too), or a recording
server (MediaMTX) - both take priority: a pushed clip replaces the one recorded here.
Odoo-side recording needs ffmpeg on the Odoo server. Events of the same camera inside the "gap" share one clip,
so a busy camera does not start an ffmpeg process per frame."""
import logging
import os
import shutil
import subprocess
import tempfile
import time
from datetime import timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class CctvEventClipJob(models.Model):
    _name = 'cctv.event.clip.job'
    _description = 'Event Clip Recording Job'
    _order = 'id'

    event_id = fields.Many2one('cctv.event', required=True, ondelete='cascade', index=True)
    camera_id = fields.Many2one(related='event_id.camera_id', store=True, index=True)
    master_id = fields.Many2one('cctv.event.clip.job', string='Shares the clip of', ondelete='set null')
    state = fields.Selection([('pending', 'Pending'), ('running', 'Recording'), ('done', 'Done'), ('shared', 'Shared clip'),
                              ('failed', 'Failed'), ('skipped', 'Skipped')], default='pending', index=True)
    error = fields.Char()
    seconds = fields.Integer()

    @api.model
    def _param(self, key, default):
        return self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.' + key) or default

    @api.model
    def enqueue(self, event):
        """Called for every new event that has no clip. Never raises."""
        try:
            if self._param('auto_clip', 'True') != 'True' or event.has_clip:
                return
            if not shutil.which('ffmpeg'):
                return                                  # the event form explains how to fix it
            if self._param('clip_all_events', 'False') != 'True' and not event._drive_worthy():
                return          # plain 'person walking' detections arrive every frame; flagged events always get a clip
            gap = int(self._param('clip_gap_seconds', 20))
            seconds = max(4, min(int(self._param('clip_seconds', 12)), 60))
            master = self.sudo().search([('camera_id', '=', event.camera_id.id), ('state', 'in', ('pending', 'running', 'done')),
                                         ('master_id', '=', False),
                                         ('create_date', '>=', fields.Datetime.now() - timedelta(seconds=gap))], limit=1)
            self.sudo().create({'event_id': event.id, 'master_id': master.id or False, 'seconds': seconds,
                                'state': 'shared' if master and master.state == 'done' else 'pending'})
            if master and master.state == 'done':
                event.sudo().write({'clip_event_id': master.event_id.id, 'has_clip': True, 'clip_source': 'shared'})
                return
            cron = self.env.ref('cctv_vision_plus.cron_cctv_event_clips', raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()
        except Exception:
            _logger.exception('could not queue a clip for event %s', event.id)

    # ------------------------------------------------------------------ worker
    @api.model
    def cron_record_clips(self, limit=None):
        """Records the pending masters in parallel (max N ffmpeg at once), then settles the jobs that share a clip."""
        limit = int(limit or self._param('clip_parallel', 4))
        late = int(self._param('clip_max_delay_seconds', 90))
        now = fields.Datetime.now()
        pending = self.sudo().search([('state', '=', 'pending'), ('master_id', '=', False)], limit=limit)
        running = []
        for job in pending:
            if (now - job.create_date).total_seconds() > late:     # wrong footage is worse than none
                job.write({'state': 'skipped', 'error': _('Too late to record - the footage would not show the event')})
                continue
            cam = job.camera_id.sudo()
            rtsp = cam._effective_rtsp_url()
            if not rtsp:
                job.write({'state': 'failed', 'error': _('Camera has no RTSP URL / IP address')})
                continue
            fd, path = tempfile.mkstemp(suffix='.mp4', prefix='cctvclip_')
            os.close(fd)
            cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-rtsp_transport', 'tcp', '-i', rtsp, '-t', str(job.seconds),
                   '-an', '-c:v', 'copy', '-movflags', '+faststart', path]
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except OSError as exc:
                job.write({'state': 'failed', 'error': str(exc)[:200]})
                continue
            job.write({'state': 'running'})
            running.append((job, proc, path))
        if running:
            self.env.cr.commit()             # make "Recording" visible while ffmpeg runs
        deadline = time.time() + 120
        for job, proc, path in running:
            try:
                _out, err = proc.communicate(timeout=max(5, deadline - time.time()))
            except subprocess.TimeoutExpired:
                proc.kill()
                _out, err = proc.communicate()
            self._finish(job, proc.returncode, err, path)
        self._settle_shared()

    @api.model
    def _finish(self, job, code, err, path):
        try:
            if code != 0 or not os.path.exists(path) or os.path.getsize(path) < 2048:
                job.write({'state': 'failed', 'error': (err or b'').decode(errors='ignore')[:200] or _('ffmpeg produced no video')})
                return
            if job.event_id.has_clip and job.event_id.clip_source == 'ai':
                job.write({'state': 'skipped', 'error': _('A better clip was pushed by the AI service')})
                return
            path = self._ensure_browser_codec(path)
            with open(path, 'rb') as fh:
                data = fh.read()
            import base64
            job.event_id.sudo().set_clip(base64.b64encode(data), source='odoo')
            job.write({'state': 'done', 'error': False})
        except Exception as exc:
            _logger.exception('clip job %s failed', job.id)
            job.write({'state': 'failed', 'error': str(exc)[:200]})
        finally:
            for p in (path,):
                try:
                    os.remove(p)
                except OSError:
                    pass

    @api.model
    def _ensure_browser_codec(self, path):
        """Browsers play H.264 only: cameras sending H.265 are re-encoded."""
        if not shutil.which('ffprobe'):
            return path
        probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name',
                                '-of', 'csv=p=0', path], capture_output=True, timeout=20)
        if probe.stdout.decode().strip() in ('h264', ''):
            return path
        out = path + '.h264.mp4'
        subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', path, '-an', '-c:v', 'libx264', '-preset', 'veryfast',
                        '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out], capture_output=True, timeout=120)
        if os.path.exists(out) and os.path.getsize(out) > 2048:
            os.remove(path)
            return out
        return path

    @api.model
    def _settle_shared(self):
        for job in self.sudo().search([('master_id', '!=', False), ('state', '=', 'pending')]):
            master = job.master_id
            if master.state == 'done':
                job.event_id.sudo().write({'clip_event_id': master.event_id.id, 'has_clip': True, 'clip_source': 'shared'})
                job.write({'state': 'shared'})
            elif master.state in ('failed', 'skipped'):
                job.write({'state': master.state, 'error': master.error})

    @api.model
    def _gc_old(self):
        self.sudo().search([('create_date', '<', fields.Datetime.now() - timedelta(days=14))]).unlink()
