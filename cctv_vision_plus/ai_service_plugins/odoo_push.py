# -*- coding: utf-8 -*-
"""Tiny client for the cctv_vision_plus endpoints. Needs: pip install requests"""
import base64

import requests


class OdooVision:
    def __init__(self, base_url, api_key, timeout=10, db=None):
        self.base, self.key, self.timeout, self.db = base_url.rstrip('/'), api_key, timeout, db

    def _post(self, path, payload):
        r = requests.post(self.base + path + ('?db=' + self.db if self.db else ''), json=payload,
                          headers={'X-CCTV-API-KEY': self.key, 'Content-Type': 'application/json'}, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        return data.get('result', data)

    @staticmethod
    def jpeg_b64(frame_bgr):
        import cv2
        ok, buf = cv2.imencode('.jpg', frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return base64.b64encode(buf).decode() if ok else None

    def push_container(self, camera_code, number, size_type=None, confidence=0.0, direction=None, truck_plate=None, frame=None):
        return self._post('/cctv/api/container', {'camera_code': camera_code, 'container_no': number, 'size_type': size_type,
                          'confidence': confidence, 'direction': direction, 'truck_plate': truck_plate,
                          'snapshot_base64': self.jpeg_b64(frame) if frame is not None else None})

    def push_violation(self, camera_code, violation_type, plate=None, frame=None, **extra):
        return self._post('/cctv/api/traffic_violation', dict(extra, camera_code=camera_code, violation_type=violation_type,
                          license_plate=plate, snapshot_base64=self.jpeg_b64(frame) if frame is not None else None))

    def push_parking(self, camera_code, total, occupied, slot_states=None, frame=None):
        return self._post('/cctv/api/parking', {'camera_code': camera_code, 'total_slots': total, 'occupied_slots': occupied,
                          'slot_states': slot_states, 'snapshot_base64': self.jpeg_b64(frame) if frame is not None else None})

    def push_meter(self, meter_code, value, raw_text=None, confidence=0.0, frame=None):
        return self._post('/cctv/api/meter_reading', {'meter_code': meter_code, 'value': value, 'raw_text': raw_text,
                          'confidence': confidence, 'snapshot_base64': self.jpeg_b64(frame) if frame is not None else None})

    def push_event_clip(self, event_id, clip_b64):
        """Attach a clip (base64 MP4 from ClipBuffer.make_clip) to an event already pushed."""
        return self._post('/cctv/api/event_clip', {'event_id': event_id, 'clip_base64': clip_b64})

    def push_speed(self, camera_code, vehicles, frame=None):
        """vehicles: [{'track_id':1,'vehicle_type':'car','speed_kph':63.4,'lane':2,'direction':'away','plate':None}]"""
        return self._post('/cctv/api/speed', {'camera_code': camera_code, 'vehicles': vehicles,
                          'snapshot_base64': self.jpeg_b64(frame) if frame is not None else None})

    def push_tables(self, camera_code, tables):
        """tables: [{'code':'T01','occupied':True,'people':3}] (TableDebouncer.payload gives exactly this)"""
        return self._post('/cctv/api/table_status', {'camera_code': camera_code, 'tables': tables})

    def push_desks(self, camera_code, desks, frame=None):
        """desks: [{'code':'D01','status':'working'}]"""
        return self._post('/cctv/api/workstation_status', {'camera_code': camera_code, 'desks': desks,
                          'snapshot_base64': self.jpeg_b64(frame) if frame is not None else None})

    # ---- endpoints of the base module (cctv_management)
    def config(self, have_version=None):
        """The whole AI configuration; {'changed': False} when have_version is current."""
        return self._post('/cctv/api/config', {'have_version': have_version} if have_version else {})

    def heartbeat(self, camera_code):
        return self._post('/cctv/api/heartbeat', {'camera_code': camera_code})

    def push_event(self, camera_code, detection_type='human', behavior_type='none', confidence=0.0, bbox=None,
                   frame_size=None, track_id=None, frame=None, source='example-worker', **extra):
        """bbox = (x, y, w, h) in frame pixels; frame_size = (w, h). Green box when behavior_type is 'none', red otherwise."""
        payload = dict(extra, camera_code=camera_code, detection_type=detection_type, behavior_type=behavior_type,
                       confidence=confidence, source_service=source)
        if bbox:
            payload['bounding_box'] = {'x': int(bbox[0]), 'y': int(bbox[1]), 'w': int(bbox[2]), 'h': int(bbox[3])}
        if frame_size:
            payload['frame_size'] = {'w': int(frame_size[0]), 'h': int(frame_size[1])}
        if track_id is not None:
            payload['track_id'] = track_id
        if frame is not None:
            payload['snapshot_base64'] = self.jpeg_b64(frame)
        return self._post('/cctv/api/event', payload)
