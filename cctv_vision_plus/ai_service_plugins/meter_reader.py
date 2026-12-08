# -*- coding: utf-8 -*-
"""Drum-counter reading by voting (reel 'Water meter': 30 frames -> one stable value).

Each frame gives one digit per drum (None when the drum is between two digits). A drum value is accepted
when one digit wins a clear majority; otherwise the whole reading is withheld rather than guessed.
"""
from collections import Counter


class DrumVoter:
    def __init__(self, drums=8, decimals=3, majority=0.6):
        self.drums, self.decimals, self.majority = drums, decimals, majority
        self.frames = []

    def add(self, digits):
        """digits: list of length `drums` of int/str/None."""
        if len(digits) == self.drums:
            self.frames.append(digits)

    def result(self):
        """Returns (value, raw_text, agreement_pct) or None when any drum has no clear majority."""
        if not self.frames:
            return None
        out, agree = [], []
        for d in range(self.drums):
            c = Counter(str(f[d]) for f in self.frames if f[d] is not None and str(f[d]).isdigit())
            n = sum(c.values())
            if not n:
                return None
            digit, k = c.most_common(1)[0]
            if k / n < self.majority:
                return None
            out.append(digit)
            agree.append(k / len(self.frames))
        raw = ''.join(out)
        value = int(raw) / (10 ** self.decimals)
        return value, raw, round(100.0 * sum(agree) / len(agree), 1)

    def reset(self):
        self.frames = []
