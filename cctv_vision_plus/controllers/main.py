# -*- coding: utf-8 -*-
"""REST endpoints for the new vision analytics. Same auth as the main module:
header X-CCTV-API-KEY = system parameter cctv_management.api_key."""
import html
import json
import logging

from odoo import http
from odoo.addons.cctv_management.controllers.main import CctvApiController, _check_api_key
from odoo.http import request

from .wall_page import WALL_HTML

_logger = logging.getLogger(__name__)


def _payload():
    try:
        return json.loads(request.httprequest.data or b'{}')
    except ValueError:
        return {}


def _camera(payload):
    return request.env['cctv.camera'].sudo().search([('camera_code', '=', payload.get('camera_code'))], limit=1)


def _bbox_vals(p):
    """Box + tracker id for the Live Monitor / wall display (green and red marks). Accepts BOTH spellings:
    the base-module one {"bounding_box": {x,y,w,h}, "frame_size": {w,h}, "track_id"} and the short one
    {"bbox": {x,y,w,h}, "frame_w", "frame_h", "track_id"}."""
    out = {}
    box = p.get('bounding_box') or p.get('bbox')
    if isinstance(box, dict) and all(k in box for k in ('x', 'y', 'w', 'h')):
        out['bounding_box'] = json.dumps({k: box[k] for k in ('x', 'y', 'w', 'h')})
        size = p.get('frame_size') or {}
        out['frame_width'] = int(size.get('w') or p.get('frame_w') or 0)
        out['frame_height'] = int(size.get('h') or p.get('frame_h') or 0)
    if p.get('track_id') not in (None, ''):
        out['track_ref'] = str(p['track_id'])[:32]
    return out


def _ts(value):
    return (value or '').replace('T', ' ')[:19] or False


def _store_clip(event, b64):
    """Never lets a bad clip break the event that was already created."""
    try:
        event.sudo().set_clip(b64)
        return True
    except Exception as exc:
        _logger.warning('clip for event %s rejected: %s', event.id, exc)
        return False


class CctvVisionController(http.Controller):

    @http.route('/cctv/api/event_clip', type='json', auth='public', methods=['POST'], csrf=False)
    def event_clip(self, **kwargs):
        """Attach a video clip to an event the AI service already pushed.
        Body: {"event_id": 123, "clip_base64": "<mp4 H.264, base64>"}   (or "camera_code" + "event_time" to find it)"""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        env = request.env
        event = env['cctv.event'].sudo().browse(int(p.get('event_id') or 0)).exists()
        if not event:
            return {'error': 'event_not_found'}
        if not p.get('clip_base64'):
            return {'error': 'clip_missing'}
        try:
            event.set_clip(p['clip_base64'])
        except Exception as exc:
            return {'error': 'clip_rejected', 'detail': str(exc)[:200]}
        return {'status': 'ok', 'event_id': event.id, 'clip_url': '/cctv/event/%s/clip' % event.id}

    @http.route('/cctv/event/<int:event_id>/clip', type='http', auth='user', methods=['GET'])
    def event_clip_download(self, event_id, **kwargs):
        event = request.env['cctv.event'].browse(event_id).exists()
        if not event or not event.has_clip:
            return request.not_found()
        holder = event._clip_holder()
        stream = request.env['ir.binary']._get_stream_from(holder, 'clip', filename='event_%s.mp4' % event.id,
                                                             mimetype='video/mp4')
        return stream.get_response()

    @http.route('/cctv/api/container', type='json', auth='public', methods=['POST'], csrf=False)
    def container(self, **kwargs):
        """Body: {"camera_code": "CAM-0001", "container_no": "EITU0509780", "size_type": "22G1",
                  "confidence": 93.5, "direction": "in", "truck_plate": "DHAKA-METRO-11-1234",
                  "snapshot_base64": "..."}
        Raw OCR text is fine - Odoo normalises it, auto-corrects O/0 I/1 style slips and re-checks ISO 6346."""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        cam = _camera(p)
        if not cam:
            return {'error': 'camera_not_found'}
        if not p.get('container_no'):
            return {'error': 'container_no_missing'}
        rec = request.env['cctv.container.log'].sudo().register_container(
            cam, p['container_no'], p.get('size_type'), p.get('confidence', 0.0), p.get('direction'),
            p.get('truck_plate'), p.get('snapshot_base64'))
        extra = _bbox_vals(p)
        if extra and rec.event_id:
            rec.event_id.sudo().write(extra)
        if p.get('clip_base64') and rec.event_id and not rec.event_id.has_clip:
            _store_clip(rec.event_id, p['clip_base64'])
        return {'status': 'ok', 'id': rec.id, 'container_no': rec.container_no, 'iso_valid': rec.iso_valid,
                'read_status': rec.read_status, 'watch_hit': bool(rec.watch_id)}

    @http.route('/cctv/api/traffic_violation', type='json', auth='public', methods=['POST'], csrf=False)
    def traffic_violation(self, **kwargs):
        """Body: {"camera_code": "...", "violation_type": "red_light", "license_plate": "DHA-1234",
                  "vehicle_type": "bike", "vehicle_brand": "Honda", "signal_state": "red",
                  "seconds_after_red": 2.4, "speed_kph": 0, "confidence": 91, "snapshot_base64": "..."}"""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        cam = _camera(p)
        if not cam:
            return {'error': 'camera_not_found'}
        vals = {k: p[k] for k in ('violation_type', 'license_plate', 'vehicle_type', 'vehicle_brand', 'signal_state',
                                  'seconds_after_red', 'speed_kph', 'confidence', 'source_service') if p.get(k) not in (None, '')}
        if p.get('snapshot_base64'):
            vals['snapshot'] = p['snapshot_base64']
        vals.update({'_event_extra': _bbox_vals(p)} if _bbox_vals(p) else {})
        if p.get('event_time'):
            vals['event_time'] = _ts(p['event_time'])
        env = request.env
        rec = env['cctv.traffic.violation'].sudo().register_violation(cam, vals)
        if vals.get('license_plate'):
            vlog = env['cctv.vehicle.log'].sudo().register_plate(cam, vals['license_plate'], vals.get('vehicle_type') or 'car')
            if vals.get('vehicle_brand') and not vlog.vehicle_brand:
                vlog.vehicle_brand = vals['vehicle_brand']
            rec.vehicle_log_id = vlog.id
        if p.get('clip_base64'):
            _store_clip(rec.event_id, p['clip_base64'])
        return {'status': 'ok', 'id': rec.id, 'event_id': rec.event_id.id, 'alert_id': rec.event_id.alert_id.id or False}

    @http.route('/cctv/api/parking', type='json', auth='public', methods=['POST'], csrf=False)
    def parking(self, **kwargs):
        """Body: {"camera_code": "...", "total_slots": 120, "occupied_slots": 87, "slot_states": {"A1": true}}"""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        cam = _camera(p)
        if not cam:
            return {'error': 'camera_not_found'}
        total, occ = int(p.get('total_slots') or 0), int(p.get('occupied_slots') or 0)
        states = p.get('slot_states')
        rec = request.env['cctv.parking.status'].sudo().register_reading(
            cam, total, occ, json.dumps(states) if states else None, p.get('snapshot_base64'))
        return {'status': 'ok', 'id': rec.id, 'free_slots': rec.free_slots, 'occupancy_pct': round(rec.occupancy_pct, 1)}

    @http.route('/cctv/api/meter_reading', type='json', auth='public', methods=['POST'], csrf=False)
    def meter_reading(self, **kwargs):
        """Body: {"meter_code": "WM-01", "value": 270.079, "raw_text": "00270079", "confidence": 93.0,
                  "snapshot_base64": "..."}"""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        meter = request.env['cctv.meter'].sudo().search([('code', '=', p.get('meter_code'))], limit=1)
        if not meter:
            return {'error': 'meter_not_found'}
        try:
            value = float(p.get('value'))
        except (TypeError, ValueError):
            return {'error': 'value_invalid'}
        rec = request.env['cctv.meter.reading'].sudo().register_reading(
            meter, value, p.get('raw_text'), p.get('confidence', 0.0), p.get('snapshot_base64'), _ts(p.get('reading_time')))
        return {'status': 'ok', 'id': rec.id, 'state': rec.state, 'delta': rec.delta}

    @http.route('/cctv/api/speed', type='json', auth='public', methods=['POST'], csrf=False)
    def speed(self, **kwargs):
        """Body: {"camera_code": "...", "vehicles": [{"track_id": 12, "vehicle_type": "car", "speed_kph": 63.4,
                  "lane": 2, "direction": "away", "plate": "DHA-1234"}], "snapshot_base64": "..."}
        Samples are stored for statistics; every vehicle above the camera's limit raises ONE Speeding violation."""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        cam = _camera(p)
        if not cam:
            return {'error': 'camera_not_found'}
        stored, violations = request.env['cctv.speed.sample'].sudo().register_samples(
            cam, p.get('vehicles') or [], p.get('snapshot_base64'))
        if p.get('clip_base64') and violations:
            _store_clip(violations[0].event_id, p['clip_base64'])
        return {'status': 'ok', 'stored': stored, 'violations': violations.ids}

    @http.route('/cctv/api/table_status', type='json', auth='public', methods=['POST'], csrf=False)
    def table_status(self, **kwargs):
        """Body: {"camera_code": "...", "tables": [{"code": "T01", "occupied": true, "people": 3, "cleaned": false}]}
        "cleaned": true is for a staff-cleaning detector or a button; staff can also press Mark Cleaned in Odoo."""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        cam = _camera(p)
        if not cam:
            return {'error': 'camera_not_found'}
        Table = request.env['cctv.table'].sudo()
        out = {}
        for t in p.get('tables') or []:
            if not t.get('code'):
                continue
            rec = Table.apply_reading(cam, t['code'], bool(t.get('occupied')), int(t.get('people') or 0),
                                      bool(t.get('cleaned')))
            out[rec.code] = rec.state
        return {'status': 'ok', 'tables': out}

    @http.route('/cctv/api/workstation_status', type='json', auth='public', methods=['POST'], csrf=False)
    def workstation_status(self, **kwargs):
        """Body: {"camera_code": "...", "desks": [{"code": "D01", "status": "working|idle|phone|absent|detecting"}],
                  "snapshot_base64": "..."}   (snapshot is attached only if an event is raised)"""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        cam = _camera(p)
        if not cam:
            return {'error': 'camera_not_found'}
        Ws = request.env['cctv.workstation'].sudo()
        out = {}
        for d in p.get('desks') or []:
            rec = Ws.apply_reading(cam, d.get('code'), d.get('status'), p.get('snapshot_base64'))
            if rec:
                out[rec.code] = rec.status
        return {'status': 'ok', 'desks': out}

    # ------------------------------------------------------------------ wall monitor (token link, no login)
    def _wall(self, token):
        return request.env['cctv.wall.display'].sudo().search([('token', '=', token), ('active', '=', True)], limit=1)

    @http.route('/cctv/wall/<string:token>', type='http', auth='public', methods=['GET'])
    def wall_page(self, token, **kwargs):
        wall = self._wall(token)
        if not wall:
            return request.not_found()
        page = WALL_HTML.replace('__TITLE__', html.escape(wall.name)).replace('__TOKEN__', html.escape(token, quote=True))
        return request.make_response(page, headers=[
            ('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store'),
            ('Referrer-Policy', 'no-referrer'), ('X-Robots-Tag', 'noindex')])

    @http.route('/cctv/wall/<string:token>/state', type='http', auth='public', methods=['GET'])
    def wall_state(self, token, **kwargs):
        wall = self._wall(token)
        if not wall:
            return request.not_found()
        return request.make_json_response(wall.build_state(), headers=[('Cache-Control', 'no-store')])

    # ------------------------------------------------------------------ AI training dataset
    @http.route('/cctv/training/export/<int:wizard_id>', type='http', auth='user', methods=['GET'])
    def training_export(self, wizard_id, **kwargs):
        user = request.env.user
        if not (user.has_group('cctv_management.group_cctv_admin') or user.has_group('cctv_management.group_cctv_security_manager')):
            return request.not_found()
        wiz = request.env['cctv.training.export'].browse(wizard_id).exists()
        if not wiz or wiz.create_uid.id != user.id:
            return request.not_found()
        data = wiz.build_zip()
        return request.make_response(data, headers=[
            ('Content-Type', 'application/zip'), ('Content-Length', str(len(data))),
            ('Content-Disposition', 'attachment; filename="cctv_training_dataset.zip"')])

    # ------------------------------------------------------------------ AI service: training feedback (API key)
    @http.route('/cctv/api/training_feedback', type='json', auth='public', methods=['POST'], csrf=False)
    def training_feedback(self, **kwargs):
        """Body: {"days": 60}  ->  {"rows": [{"camera_code", "behavior_type", "correct", "false_positive"}]}
        The counts of events people labelled 'Correct' / 'False alarm' in AI Training (used for auto-tuning)."""
        if not _check_api_key():
            return {'error': 'unauthorized'}
        p = _payload()
        from datetime import timedelta
        from odoo import fields as ofields
        since = ofields.Datetime.now() - timedelta(days=int(p.get('days') or 60))
        env = request.env
        groups = env['cctv.event'].sudo().read_group(
            [('training_label', '!=', 'unlabeled'), ('event_time', '>=', since)],
            ['camera_id', 'behavior_type', 'training_label'], ['camera_id', 'behavior_type', 'training_label'], lazy=False)
        codes = {c.id: c.camera_code for c in env['cctv.camera'].sudo().browse([g['camera_id'][0] for g in groups if g['camera_id']])}
        rows = {}
        for g in groups:
            if not g['camera_id']:
                continue
            key = (codes.get(g['camera_id'][0]), g['behavior_type'] or 'none')
            row = rows.setdefault(key, {'camera_code': key[0], 'behavior_type': key[1], 'correct': 0, 'false_positive': 0})
            row['correct' if g['training_label'] == 'correct' else 'false_positive'] += g['__count']
        return {'rows': list(rows.values())}

    @http.route('/cctv/api/training_dataset', type='http', auth='public', methods=['GET', 'POST'], csrf=False)
    def training_dataset(self, **kwargs):
        """The labelled-snapshot dataset as a zip (same content as AI Training > Export Dataset). Header X-CCTV-API-KEY.
        Query: days (default 90), max_images (default 3000)."""
        if not _check_api_key():
            return request.make_response('unauthorized', status=401)
        from datetime import timedelta
        from odoo import fields as ofields
        days = int(kwargs.get('days') or 90)
        wiz = request.env['cctv.training.export'].sudo().create({
            'date_from': ofields.Date.today() - timedelta(days=days), 'date_to': ofields.Date.today(),
            'include_correct': True, 'include_false': True, 'include_unlabeled': False,
            'max_images': int(kwargs.get('max_images') or 3000)})
        data = wiz.build_zip()
        return request.make_response(data, headers=[('Content-Type', 'application/zip'), ('Content-Length', str(len(data)))])


class CctvApiControllerBrand(CctvApiController):
    """Lets the existing /cctv/api/event also carry vehicle make / colour / plate confidence:
    "vehicle": {"license_plate": "...", "brand": "Toyota", "model": "Corolla", "color": "white", ...}"""

    @http.route('/cctv/api/event', type='json', auth='public', methods=['POST'], csrf=False)
    def push_event(self, **kwargs):
        result = super().push_event(**kwargs)
        try:
            if isinstance(result, dict) and result.get('event_id') and _payload().get('clip_base64'):
                _store_clip(request.env['cctv.event'].sudo().browse(result['event_id']), _payload()['clip_base64'])
        except Exception:
            _logger.exception('could not store event clip')
        try:
            if isinstance(result, dict) and result.get('event_id'):
                veh = (_payload().get('vehicle') or {})
                if veh.get('license_plate') and any(veh.get(k) for k in ('brand', 'model', 'color')):
                    event = request.env['cctv.event'].sudo().browse(result['event_id'])
                    vlog = event.vehicle_log_id
                    if vlog:
                        vlog.write({k: v for k, v in {
                            'vehicle_brand': veh.get('brand'), 'vehicle_model': veh.get('model'),
                            'vehicle_color': veh.get('color'), 'brand_confidence': veh.get('brand_confidence', 0.0),
                            'plate_confidence': veh.get('plate_confidence', 0.0)}.items() if v})
        except Exception:   # brand info must never break event intake
            _logger.exception('could not store vehicle brand')
        return result
