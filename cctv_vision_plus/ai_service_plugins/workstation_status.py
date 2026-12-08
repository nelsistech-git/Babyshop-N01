# -*- coding: utf-8 -*-
"""Desk status: detecting -> working / idle / phone / absent, debounced per desk."""


class DeskTracker:
    def __init__(self, absent_after=30, phone_after=5, idle_after=120, warmup=5):
        self.absent_after, self.phone_after, self.idle_after, self.warmup = absent_after, phone_after, idle_after, warmup
        self.first = None
        self.last_person = None
        self.phone_since = None
        self.still_since = None

    def update(self, now, person_present, phone_in_hand=False, moving=True):
        if self.first is None:
            self.first = now
        if person_present:
            self.last_person = now
        else:
            self.phone_since = self.still_since = None
            if self.last_person is None:
                return 'detecting' if now - self.first < self.warmup else 'absent'
            return 'absent' if now - self.last_person >= self.absent_after else 'working'
        if phone_in_hand:
            self.phone_since = self.phone_since or now
        else:
            self.phone_since = None
        if moving:
            self.still_since = None
        else:
            self.still_since = self.still_since or now
        if now - self.first < self.warmup:
            return 'detecting'
        if self.phone_since is not None and now - self.phone_since >= self.phone_after:
            return 'phone'
        if self.still_since is not None and now - self.still_since >= self.idle_after:
            return 'idle'
        return 'working'
