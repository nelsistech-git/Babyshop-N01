# -*- coding: utf-8 -*-
"""Bay occupancy from vehicle detections: a bay is occupied when a vehicle box covers >= min_overlap of it."""


def _poly_bbox(poly):
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def occupancy(slot_polygons, vehicle_boxes, min_overlap=0.35):
    """slot_polygons: list of polygons; vehicle_boxes: [(x1,y1,x2,y2)]. Returns (total, occupied, {slot_index: bool})."""
    states = {}
    for i, poly in enumerate(slot_polygons):
        sx1, sy1, sx2, sy2 = _poly_bbox(poly)
        area = max((sx2 - sx1) * (sy2 - sy1), 1)
        taken = False
        for (x1, y1, x2, y2) in vehicle_boxes:
            iw, ih = min(sx2, x2) - max(sx1, x1), min(sy2, y2) - max(sy1, y1)
            if iw > 0 and ih > 0 and iw * ih / area >= min_overlap:
                taken = True
                break
        states['S%d' % (i + 1)] = taken
    return len(slot_polygons), sum(states.values()), states
