# -*- coding: utf-8 -*-
"""Table occupancy from person detections, with debounce so a waiter walking past does not flip a table."""


def point_in_polygon(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1:
            inside = not inside
    return inside


def count_people(tables, person_points):
    """tables: [{'code','polygon','seats'}]; person_points: [(x, y)] (feet or box centre). Returns {code: n}."""
    return {t['code']: sum(1 for p in person_points if point_in_polygon(p, t['polygon'])) for t in tables}


class TableDebouncer:
    """A table becomes occupied only after `occupied_after` s of people, and free only after `free_after` s without."""

    def __init__(self, occupied_after=20, free_after=45):
        self.on, self.off = occupied_after, free_after
        self.state = {}
        self.since = {}

    def update(self, code, people, now):
        cur = self.state.get(code, False)
        want = people > 0
        if want == cur:
            self.since.pop(code, None)
            return cur
        start = self.since.setdefault(code, now)
        if now - start >= (self.on if want else self.off):
            self.state[code] = want
            self.since.pop(code, None)
            return want
        return cur

    def payload(self, counts, now):
        return [{'code': c, 'occupied': self.update(c, n, now), 'people': n} for c, n in counts.items()]
