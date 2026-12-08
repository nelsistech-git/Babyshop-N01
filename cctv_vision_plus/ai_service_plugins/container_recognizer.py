# -*- coding: utf-8 -*-
"""Multi-frame voting for container numbers (as in the reel: many noisy reads -> one stable number).

Feed it every OCR string for a tracked container; it returns a number once enough frames agree.
OCR itself (EasyOCR / PaddleOCR / your own YOLO text model) stays in cctv_ai_service.
"""
from collections import Counter, defaultdict

import iso6346


class ContainerVoter:
    def __init__(self, min_votes=3):
        self.min_votes = min_votes
        self.votes = defaultdict(Counter)
        self.sizes = defaultdict(Counter)
        self.done = set()

    def add(self, track_id, raw_text, size_text=None, confidence=1.0):
        """Returns (number, size_type, status, score) when this track is decided, else None."""
        if track_id in self.done:
            return None
        number, status = iso6346.repair(raw_text)
        if len(number) == 11:
            # valid numbers count double: a passing check digit is strong evidence
            self.votes[track_id][number] += (2.0 if status != 'invalid' else 1.0) * max(confidence, 0.01)
        if size_text and len(iso6346.normalize(size_text)) == 4:
            self.sizes[track_id][iso6346.normalize(size_text)] += 1
        if not self.votes[track_id]:
            return None
        best, score = self.votes[track_id].most_common(1)[0]
        if score >= self.min_votes * 0.5 and (iso6346.is_valid(best) or score >= self.min_votes * 2):
            self.done.add(track_id)
            size = self.sizes[track_id].most_common(1)[0][0] if self.sizes[track_id] else None
            return best, size, ('valid' if iso6346.is_valid(best) else 'invalid'), score
        return None
