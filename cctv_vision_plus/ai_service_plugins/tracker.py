# -*- coding: utf-8 -*-
"""Small IoU / centroid tracker (pure Python): gives each detection a stable track id."""


def iou(a, b):
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw, ih = min(ax2, bx2) - max(a[0], b[0]), min(ay2, by2) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / float(a[2] * a[3] + b[2] * b[3] - inter)


class Tracker:
    def __init__(self, iou_min=0.1, max_missed=15, max_dist=120):
        self.tracks = {}            # id -> {'box', 'label', 'missed', 'age'}
        self.next_id = 1
        self.iou_min, self.max_missed, self.max_dist = iou_min, max_missed, max_dist

    @staticmethod
    def _centre(b):
        return (b[0] + b[2] / 2.0, b[1] + b[3] / 2.0)

    def update(self, detections):
        """detections: [(label, (x, y, w, h), confidence)] -> [(track_id, label, box, confidence)]"""
        unmatched = list(range(len(detections)))
        pairs = []
        for tid, t in self.tracks.items():
            for i in unmatched:
                lab, box, _c = detections[i]
                score = iou(t['box'], box)
                if score < self.iou_min:                      # fast movers: fall back to centre distance
                    (cx, cy), (tx, ty) = self._centre(box), self._centre(t['box'])
                    d = ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5
                    score = 0.05 * (1 - d / self.max_dist) if d <= self.max_dist else 0
                if score > 0:
                    pairs.append((score, tid, i))
        pairs.sort(reverse=True)
        used_t, used_d, out = set(), set(), []
        for score, tid, i in pairs:
            if tid in used_t or i in used_d:
                continue
            used_t.add(tid); used_d.add(i)
            lab, box, conf = detections[i]
            t = self.tracks[tid]
            t.update(box=box, label=lab, missed=0, age=t['age'] + 1)
            out.append((tid, lab, box, conf))
        for i, (lab, box, conf) in enumerate(detections):
            if i in used_d:
                continue
            tid = self.next_id; self.next_id += 1
            self.tracks[tid] = {'box': box, 'label': lab, 'missed': 0, 'age': 1}
            out.append((tid, lab, box, conf))
        for tid in list(self.tracks):
            if tid not in used_t and tid not in [o[0] for o in out]:
                self.tracks[tid]['missed'] += 1
                if self.tracks[tid]['missed'] > self.max_missed:
                    del self.tracks[tid]
        return out
