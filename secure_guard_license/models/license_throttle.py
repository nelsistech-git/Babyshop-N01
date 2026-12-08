# -*- coding: utf-8 -*-
import hashlib
from datetime import timedelta

from odoo import api, fields, models


class SecureGuardLicenseThrottle(models.Model):
    """Fixed-window counters used to rate-limit the public licence endpoints.

    This is the application-level fallback described in docs/02-database.md; nginx
    ``limit_req`` stays the first line of defence. Keys are hashed, so neither client IP
    addresses nor serial hashes are stored in readable form. No user has ACL access:
    only the service layer (sudo) touches it.
    """

    _name = 'secure.guard.license.throttle'
    _description = 'Secure Guard Rate-limit Counter'

    key = fields.Char(required=True, index=True)
    window_start = fields.Datetime(required=True)
    count = fields.Integer(default=0)

    _sql_constraints = [('key_uniq', 'unique(key)', 'Duplicate throttle key.')]

    @api.model
    def _key(self, *parts):
        return hashlib.sha256('|'.join(parts).encode()).hexdigest()

    @api.model
    def _peek(self, key, window_s):
        """Current count inside the live window (0 if the window has lapsed)."""
        now = fields.Datetime.now()
        self.env.cr.execute(
            'SELECT count, window_start FROM secure_guard_license_throttle WHERE key = %s', [key])
        row = self.env.cr.fetchone()
        if not row or row[1] + timedelta(seconds=window_s) <= now:
            return 0, 0
        return row[0], max(1, int((row[1] + timedelta(seconds=window_s) - now).total_seconds()))

    @api.model
    def _hit(self, key, window_s):
        """Atomically add one to the counter, restarting the window when it has lapsed."""
        now = fields.Datetime.now()
        cutoff = now - timedelta(seconds=window_s)
        self.env.cr.execute(
            """
            INSERT INTO secure_guard_license_throttle (key, window_start, count, create_date,
                                                       write_date)
            VALUES (%(k)s, %(now)s, 1, %(now)s, %(now)s)
            ON CONFLICT (key) DO UPDATE SET
                count = CASE WHEN secure_guard_license_throttle.window_start <= %(cut)s
                             THEN 1 ELSE secure_guard_license_throttle.count + 1 END,
                window_start = CASE WHEN secure_guard_license_throttle.window_start <= %(cut)s
                                    THEN %(now)s ELSE secure_guard_license_throttle.window_start END,
                write_date = %(now)s
            RETURNING count
            """, {'k': key, 'now': now, 'cut': cutoff})
        return self.env.cr.fetchone()[0]

    @api.model
    def _cron_purge(self):
        self.env.cr.execute(
            "DELETE FROM secure_guard_license_throttle WHERE window_start < %s",
            [fields.Datetime.now() - timedelta(days=1)])
        # Serials shown once by the generate wizard must not linger in the database.
        self.env.cr.execute(
            "UPDATE secure_guard_license_generate_wizard SET serials_text = NULL "
            "WHERE serials_text IS NOT NULL AND create_date < %s",
            [fields.Datetime.now() - timedelta(minutes=15)])
