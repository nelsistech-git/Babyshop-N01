# -*- coding: utf-8 -*-
"""Wall display: ONE link that shows many cameras in a grid on a monitor / TV.
When AI flags something (red mark) the page switches that camera to full screen automatically."""
import secrets
import time
from datetime import timedelta

from odoo import _, api, fields, models


class CctvWallDisplay(models.Model):
    _name = 'cctv.wall.display'
    _description = 'Wall Display (monitor link)'
    _order = 'name'

    name = fields.Char(required=True, help='e.g. Control room TV, Reception monitor')
    active = fields.Boolean(default=True)
    token = fields.Char(readonly=True, copy=False, index=True, default=lambda s: secrets.token_urlsafe(18))
    group_id = fields.Many2one('cctv.camera.group', string='Camera Grid (Live Monitor group)',
                               help='Use the cameras of a Live Monitor grid layout.')
    camera_ids = fields.Many2many('cctv.camera', string='Or pick cameras',
                                  help='Leave both empty to show every camera of the chosen site (or all cameras).')
    office_id = fields.Many2one('cctv.office', string='Site')
    camera_count = fields.Integer(compute='_compute_cameras')
    link = fields.Char(compute='_compute_link', string='Monitor Link')

    alert_hold_seconds = fields.Integer(default=25, help='Stay on the alert camera this long after the last red mark.')
    show_overlay = fields.Boolean(default=True, string='Show green / red boxes')
    sound = fields.Boolean(default=True, string='Beep on alert',
                           help='Browsers only allow sound after one click on the page (a button appears on the monitor).')
    fullscreen_on_alert = fields.Boolean(default=True, string='Full screen on red mark')
    only_flagged_events = fields.Boolean(default=False, string='Only show cameras with AI enabled')

    layout = fields.Selection([
        ('panel', 'Master screen: every camera with its AI details beside it'),
        ('grid', 'Cameras only (plain grid)'),
    ], default='panel', required=True, string='Screen layout')
    show_identities = fields.Boolean(
        default=True, string='Show names and plates',
        help='Recognised person names and number plates in the AI details. Untick for a public screen (reception, lobby).')
    panel_events = fields.Integer(default=5, string='Recent events per camera',
                                  help='How many latest AI events are listed beside each camera (1-8).')

    _sql_constraints = [('token_uniq', 'unique(token)', 'Token must be unique.')]

    def _cameras(self):
        self.ensure_one()
        Camera = self.env['cctv.camera'].sudo()
        cams = self.camera_ids | self.group_id.camera_ids
        if not cams:
            domain = [('office_id', '=', self.office_id.id)] if self.office_id else []
            cams = Camera.search(domain)
        if self.only_flagged_events:
            cams = cams.filtered('ai_active')
        return cams.sudo().filtered(lambda c: c.active if 'active' in c._fields else True)

    @api.depends('camera_ids', 'group_id', 'office_id', 'only_flagged_events')
    def _compute_cameras(self):
        for rec in self:
            rec.camera_count = len(rec._cameras()) if rec.id else 0

    def _compute_link(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url') or ''
        db = self.env.cr.dbname
        for rec in self:
            rec.link = '%s/cctv/wall/%s?db=%s' % (base.rstrip('/'), rec.token, db) if rec.token else False

    def action_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.link, 'target': 'new'}

    def action_regenerate_token(self):
        """Old links stop working immediately (use when a link was shared by mistake)."""
        for rec in self:
            rec.sudo().token = secrets.token_urlsafe(18)
        return True

    # ------------------------------------------------------------------ AI details beside each camera
    # The slow part (today's totals, last events, plates, footfall) is cached ~6 s per monitor and per worker,
    # so several TVs polling every 1.5 s do not hammer the database.
    _DETAILS_CACHE = {}
    _DETAILS_TTL = 6.0

    def _ai_details(self, cams):
        """{camera_id: dict} - what the side panel of each camera shows. Read only, never raises."""
        self.ensure_one()
        key = (self.id, tuple(sorted(cams.ids)), self.show_identities, self.panel_events)
        hit = self._DETAILS_CACHE.get(key)
        if hit and time.monotonic() - hit[0] < self._DETAILS_TTL:
            return hit[1]
        try:
            data = self._compute_ai_details(cams)
        except Exception:  # a broken optional table must never blank the TV
            data = {}
        if len(self._DETAILS_CACHE) > 200:
            self._DETAILS_CACHE.clear()
        self._DETAILS_CACHE[key] = (time.monotonic(), data)
        return data

    def _compute_ai_details(self, cams):
        Event = self.env['cctv.event'].sudo()
        now = fields.Datetime.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        normal = list(self.env['cctv.camera']._LIVE_NORMAL_BEHAVIORS)
        flagged_domain = ['|', ('behavior_type', 'not in', normal), ('detection_type', 'in', ['fire', 'smoke', 'tamper'])]
        beh_label = dict(Event._fields['behavior_type'].selection)
        det_label = dict(Event._fields['detection_type'].selection)
        out = {c.id: {'today': 0, 'today_red': 0, 'events': [], 'people': [], 'plates': [], 'footfall': None,
                      'queue': None} for c in cams}
        if not cams:
            return out

        for grp in Event.read_group([('camera_id', 'in', cams.ids), ('event_time', '>=', today)],
                                    ['camera_id'], ['camera_id']):
            out[grp['camera_id'][0]]['today'] = grp['camera_id_count']
        for grp in Event.read_group([('camera_id', 'in', cams.ids), ('event_time', '>=', today)] + flagged_domain,
                                    ['camera_id'], ['camera_id']):
            out[grp['camera_id'][0]]['today_red'] = grp['camera_id_count']

        keep = max(1, min(int(self.panel_events or 5), 8))
        recent = Event.search([('camera_id', 'in', cams.ids), ('event_time', '>=', now - timedelta(minutes=30))],
                              order='event_time desc, id desc', limit=40 * len(cams))
        for ev in recent:
            d = out[ev.camera_id.id]
            flagged = ev.behavior_type not in normal or ev.detection_type in ('fire', 'smoke', 'tamper')
            name = ev.person_id.name if (self.show_identities and ev.person_id) else ''
            if name and name not in d['people'] and len(d['people']) < 4:
                d['people'].append(name)
            if len(d['events']) < keep:
                label = beh_label.get(ev.behavior_type) if ev.behavior_type not in normal \
                    else det_label.get(ev.detection_type, '')
                last = d['events'][-1] if d['events'] else None
                if last and last['label'] == label and last['red'] == flagged and last['who'] == name:
                    last['n'] += 1          # same thing again: one line with a counter, not 20 lines
                    continue
                d['events'].append({'label': label or '', 'det': ev.detection_type, 'red': flagged, 'who': name,
                                    'conf': round(ev.confidence or 0), 'n': 1,
                                    'age': int((now - ev.event_time).total_seconds())})

        if self.show_identities and 'cctv.vehicle.log' in self.env:
            logs = self.env['cctv.vehicle.log'].sudo().search(
                [('camera_id', 'in', cams.ids), ('entry_time', '>=', now - timedelta(minutes=30))],
                order='entry_time desc, id desc', limit=10 * len(cams))
            for lg in logs:
                d = out[lg.camera_id.id]
                if len(d['plates']) >= 3 or any(p['plate'] == lg.license_plate for p in d['plates']):
                    continue
                brand = ' '.join(x for x in (getattr(lg, 'vehicle_color', ''), getattr(lg, 'vehicle_brand', ''),
                                             getattr(lg, 'vehicle_model', '')) if x)
                d['plates'].append({'plate': lg.license_plate or '', 'kind': brand or (lg.vehicle_type or ''),
                                    'speed': round(lg.speed_kph or 0), 'ok': bool(lg.is_authorized),
                                    'age': int((now - lg.entry_time).total_seconds()) if lg.entry_time else 0})

        counters = self.env['cctv.camera'].sudo().get_live_tracking(cams.ids, window_seconds=2, include_counters=True)
        for cid, c in counters.items():
            out[cid]['footfall'] = c.get('footfall')
            out[cid]['queue'] = c.get('queue')
        return out

    # ------------------------------------------------------------------ data for the page
    def build_state(self):
        """Everything the monitor page needs, using the same tracking data as the Live Monitor."""
        self.ensure_one()
        cams = self._cameras()
        live = self.env['cctv.camera'].sudo().get_live_tracking(cams.ids, window_seconds=8) if cams else {}
        details = self._ai_details(cams) if self.layout == 'panel' else {}
        out = []
        for cam in cams:
            d = live.get(cam.id, {})
            alerts = d.get('alerts') or []
            tracks = d.get('tracks', [])
            counts = {}
            for tr in tracks:
                counts[tr.get('det') or 'other'] = counts.get(tr.get('det') or 'other', 0) + 1
            ai = dict(details.get(cam.id) or {})
            ai.update({'state': d.get('ai_state') or cam.ai_state, 'counts': counts,
                       'people_now': d.get('people', 0), 'caps': d.get('caps', [])})
            out.append({
                'id': cam.id, 'name': cam.name, 'stream': cam.stream_bridge_url or '',
                'health': d.get('health_status') or cam.health_status, 'frame_w': d.get('frame_w', 0),
                'frame_h': d.get('frame_h', 0), 'tracks': d.get('tracks', []), 'green': d.get('green', 0),
                'red': d.get('red', 0), 'alerts': alerts[:3], 'caps': d.get('caps', []),
                'location': ' › '.join(x for x in (cam.office_id.name, cam.floor_id.name, cam.department_id.name) if x),
                'ai': ai,
            })
        return {'title': self.name, 'hold': self.alert_hold_seconds, 'overlay': self.show_overlay, 'sound': self.sound,
                'fullscreen_on_alert': self.fullscreen_on_alert, 'layout': self.layout, 'cameras': out}
