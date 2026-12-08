# -*- coding: utf-8 -*-
"""Red-light running: a tracked vehicle crosses the stop line while the signal has been red for > grace seconds."""
import time


def signal_state(frame_bgr, roi):
    """Very small HSV classifier for a traffic-light ROI [x, y, w, h]. Returns red / yellow / green / unknown.
    Tune thresholds on your own cameras."""
    import cv2
    import numpy as np
    x, y, w, h = [int(v) for v in roi]
    crop = frame_bgr[y:y + h, x:x + w]
    if crop.size == 0:
        return 'unknown'
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    bright = hsv[:, :, 2] > 180
    sat = hsv[:, :, 1] > 90
    hue = hsv[:, :, 0]
    mask = bright & sat
    if mask.sum() < 6:
        return 'unknown'
    red = (((hue < 10) | (hue > 170)) & mask).sum()
    yellow = (((hue >= 15) & (hue <= 35)) & mask).sum()
    green = (((hue >= 45) & (hue <= 90)) & mask).sum()
    best = max((red, 'red'), (yellow, 'yellow'), (green, 'green'))
    return best[1] if best[0] >= 6 else 'unknown'


def _side(p, a, b):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


class RedLightMonitor:
    def __init__(self, stop_line, grace_seconds=1.0, cooldown=30):
        self.a, self.b = stop_line
        self.grace, self.cooldown = grace_seconds, cooldown
        self.red_since = None
        self.last_side = {}
        self.fired = {}

    def update(self, state, tracks, now=None):
        """tracks: {track_id: (cx, cy)} bottom-centre points. Returns list of (track_id, seconds_after_red)."""
        now = time.time() if now is None else now
        if state == 'red':
            if self.red_since is None:
                self.red_since = now
        elif state in ('green', 'yellow'):
            self.red_since = None
        hits = []
        for tid, pt in tracks.items():
            side = _side(pt, self.a, self.b) > 0
            prev = self.last_side.get(tid)
            self.last_side[tid] = side
            if prev is None or prev == side or self.red_since is None:
                continue
            late = now - self.red_since
            if late >= self.grace and (tid not in self.fired or now - self.fired[tid] > self.cooldown):
                self.fired[tid] = now
                hits.append((tid, round(late, 1)))
        return hits
