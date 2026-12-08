# -*- coding: utf-8 -*-
"""Example AI worker: pulls its configuration from Odoo, runs a detector + tracker on a camera / video file and pushes
speed, tables, desks, tracked events (green boxes), red-mark events and clips to the Smart CCTV endpoints.

  python example_worker.py --odoo http://host:8069 --db DB --key API_KEY [--camera CAM-0001] [--source video.mp4]
                           [--detector motion|yolo] [--red-zone "x,y,x,y,x,y,..."] [--max-seconds 60]

The camera needs its AI switches ticked and Vision Zones filled in Odoo; the worker reads them from /cctv/api/config.
It is a starting point: replace the detector, add your OCR / brand / face models, then push with the same client.
"""
import argparse
import sys
import threading
import time

import cv2

from clip_buffer import ClipBuffer
from detectors import make
from odoo_push import OdooVision
from parking_occupancy import occupancy
from speed_estimator import SpeedEstimator, band
from table_monitor import TableDebouncer, count_people, point_in_polygon
from tracker import Tracker
from workstation_status import DeskTracker


def foot(box):
    return (box[0] + box[2] / 2.0, box[1] + box[3])


def centre(box):
    return (box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)


class CameraWorker:
    def __init__(self, cam_cfg, client, detector, source=None, red_zone=None, fast=False, log=print):
        self.cfg, self.client, self.det, self.log = cam_cfg, client, detector, log
        self.code = cam_cfg['camera_code']
        self.source = source or cam_cfg.get('rtsp_url')
        self.tracker = Tracker()
        self.red_zone = red_zone
        self.clips = ClipBuffer(pre_seconds=3, fps=8)
        sp, tb, ws = cam_cfg.get('speed'), cam_cfg.get('tables'), cam_cfg.get('workstations')
        self.speed = None
        if sp and sp.get('enabled') and sp.get('calibration'):
            c = sp['calibration']
            self.speed = SpeedEstimator(c['src'], c['road_width_m'], c['road_length_m'], lanes=int(c.get('lanes', 2)))
            self.speed_every = float(sp.get('push_interval_seconds', 5))
            self.speed_limit = float(sp.get('limit_kph', 80))
        self.tables = (tb or {}).get('tables') or [] if tb and tb.get('enabled') else []
        if self.tables:
            on, off = (2, 3) if fast else (tb.get('occupied_after_seconds', 20), tb.get('free_after_seconds', 45))
            self.deb = TableDebouncer(on, off)
            self.tables_every = float(tb.get('push_interval_seconds', 5))
        self.desks = (ws or {}).get('desks') or [] if ws and ws.get('enabled') else []
        if self.desks:
            self.desk_trackers = {d['code']: DeskTracker(absent_after=3 if fast else ws.get('absent_after_seconds', 30),
                                                         phone_after=5, idle_after=3600, warmup=1 if fast else 5) for d in self.desks}
            self.desks_every = float(ws.get('push_interval_seconds', 5))
        self.last = {'speed': -1e9, 'tables': -1e9, 'desks': -1e9, 'event': {}}
        self.latest_speeds = {}
        self.red_pushed = set()
        self.threads = []

    def run(self, max_seconds=None, realtime=False):
        cap = cv2.VideoCapture(self.source)
        if not cap.isOpened():
            raise SystemExit('cannot open %s' % self.source)
        fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
        n = 0
        self.log('[%s] reading %s at %.1f fps' % (self.code, self.source, fps))
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t = n / fps                              # video time keeps file tests deterministic
            n += 1
            if max_seconds and t > max_seconds:
                break
            self.step(frame, t)
            if realtime:
                time.sleep(1.0 / fps)
        cap.release()
        for th in self.threads:                     # let pending clips finish before exiting
            th.join(timeout=30)
        self.log('[%s] done: %s frames' % (self.code, n))

    def step(self, frame, t):
        h, w = frame.shape[:2]
        self.clips.push(frame)
        tracks = self.tracker.update(self.det.detect(frame))
        # speed -----------------------------------------------------------
        if self.speed:
            for tid, lab, box, conf in tracks:
                if lab == 'vehicle':
                    r = self.speed.update(tid, foot(box), t)
                    if r:
                        self.latest_speeds[tid] = dict(r, track_id=tid, vehicle_type='car')
            if t - self.last['speed'] >= self.speed_every and self.latest_speeds:
                self.last['speed'] = t
                self.client.push_speed(self.code, list(self.latest_speeds.values()), frame=frame)
                self.log('[%s] t=%.1fs speed push: %s' % (self.code, t, [(v['track_id'], v['speed_kph']) for v in self.latest_speeds.values()]))
                self.latest_speeds = {}
        people = [centre(b) for _t, lab, b, _c in tracks if lab == 'human']      # tables / desks: box centre
        # tables ----------------------------------------------------------
        if self.tables:
            payload = self.deb.payload(count_people(self.tables, people), t)
            if t - self.last['tables'] >= self.tables_every:
                self.last['tables'] = t
                self.client.push_tables(self.code, payload)
        # desks -----------------------------------------------------------
        if self.desks:
            statuses = []
            for d in self.desks:
                present = any(point_in_polygon(p, d['polygon']) for p in people)
                statuses.append({'code': d['code'], 'status': self.desk_trackers[d['code']].update(t, present, False, True)})
            if t - self.last['desks'] >= self.desks_every:
                self.last['desks'] = t
                self.client.push_desks(self.code, statuses, frame=frame)
        # tracked events: green box, red when inside the red zone -----------
        for tid, lab, box, conf in tracks:
            red = bool(self.red_zone and point_in_polygon(foot(box), self.red_zone) and lab == 'human')   # red zone: feet
            if t - self.last['event'].get(tid, -1e9) < 2.0 and not (red and tid not in self.red_pushed):
                continue
            self.last['event'][tid] = t
            r = self.client.push_event(self.code, 'human' if lab == 'human' else 'vehicle',
                                       'restricted_entry' if red else 'none', conf, box, (w, h), tid,
                                       frame=frame if red else None)
            if red and tid not in self.red_pushed:
                self.red_pushed.add(tid)
                self.log('[%s] t=%.1fs RED track %s -> event %s' % (self.code, t, tid, (r or {}).get('event_id')))
                if isinstance(r, dict) and r.get('event_id'):
                    th = threading.Thread(target=self._send_clip, args=(r['event_id'],), daemon=True)
                    th.start()
                    self.threads.append(th)

    def _send_clip(self, event_id):
        clip = self.clips.make_clip(post_seconds=2)
        if clip:
            self.client.push_event_clip(event_id, clip)
            self.log('[%s] clip pushed for event %s' % (self.code, event_id))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--odoo', required=True)
    ap.add_argument('--key', required=True)
    ap.add_argument('--db', default='')
    ap.add_argument('--camera', help='camera code (default: first camera in the configuration)')
    ap.add_argument('--source', help='video file or stream (default: the camera rtsp_url)')
    ap.add_argument('--detector', default='motion', choices=['motion', 'yolo'])
    ap.add_argument('--red-zone', help='x,y,x,y,... polygon: people inside raise a red restricted_entry event')
    ap.add_argument('--max-seconds', type=float)
    ap.add_argument('--fast', action='store_true', help='short debounce times (tests)')
    ap.add_argument('--realtime', action='store_true')
    a = ap.parse_args()
    client = OdooVision(a.odoo, a.key, db=a.db or None)
    cfg = client.config()
    cams = (cfg.get('config') or {}).get('cameras') or cfg.get('cameras') or []
    cam = next((c for c in cams if c['camera_code'] == a.camera), None) if a.camera else (cams[0] if cams else None)
    if not cam:
        raise SystemExit('camera not found in the configuration (is an AI switch ticked and an RTSP URL set?)')
    zone = [float(v) for v in a.red_zone.split(',')] if a.red_zone else None
    zone = [(zone[i], zone[i + 1]) for i in range(0, len(zone), 2)] if zone else None
    client.heartbeat(cam['camera_code'])
    CameraWorker(cam, client, make(a.detector), a.source, zone, a.fast).run(a.max_seconds, a.realtime)


if __name__ == '__main__':
    sys.exit(main())
