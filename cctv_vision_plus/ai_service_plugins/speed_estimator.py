# -*- coding: utf-8 -*-
"""Vehicle speed from tracked boxes with a perspective ("bird's-eye") calibration, as in the reel.

Calibration: four image points of a road rectangle you measured on site, in the order top-left, top-right,
bottom-right, bottom-left, plus its real width and length in metres. Accuracy is only as good as that
measurement: re-check it against a vehicle driven at a known speed before trusting any fine or report.
"""
from collections import defaultdict, deque

import numpy as np


def homography(src, dst):
    """3x3 matrix mapping src points to dst points (4 point pairs, direct linear transform)."""
    a, b = [], []
    for (x, y), (u, v) in zip(src, dst):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b += [u, v]
    h = np.linalg.solve(np.array(a, float), np.array(b, float))
    return np.append(h, 1.0).reshape(3, 3)


def apply_h(m, point):
    x, y, w = m @ np.array([point[0], point[1], 1.0])
    return x / w, y / w


def band(speed_kph, low=60.0, high=100.0):
    return 'green' if speed_kph < low else 'yellow' if speed_kph <= high else 'red'


class SpeedEstimator:
    def __init__(self, src_pts, road_width_m, road_length_m, lanes=2, history=10, min_seconds=0.6, min_points=4):
        self.m = homography(src_pts, [(0, 0), (road_width_m, 0), (road_width_m, road_length_m), (0, road_length_m)])
        self.width, self.lanes = float(road_width_m), max(int(lanes), 1)
        self.hist = defaultdict(lambda: deque(maxlen=history))
        self.min_seconds, self.min_points = min_seconds, min_points

    def update(self, track_id, bottom_center_px, t):
        """Call once per frame per tracked vehicle (bottom-centre of its box, time in seconds).
        Returns dict(speed_kph, lane, direction) or None while there is not enough history."""
        x, y = apply_h(self.m, bottom_center_px)
        h = self.hist[track_id]
        h.append((t, x, y))
        if len(h) < self.min_points:
            return None
        t0, x0, y0 = h[0]
        t1, x1, y1 = h[-1]
        dt = t1 - t0
        if dt < self.min_seconds:
            return None
        dist = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        lane = min(self.lanes, max(1, int(x1 // (self.width / self.lanes)) + 1))
        return {'speed_kph': round(dist / dt * 3.6, 1), 'lane': lane,
                'direction': 'towards' if y1 > y0 else 'away'}

    def forget(self, track_id):
        self.hist.pop(track_id, None)
