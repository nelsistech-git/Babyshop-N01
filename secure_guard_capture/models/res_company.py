# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import capture_logic as cl

DEFAULT_SKIP = 'keepass.exe\nkeepassxc.exe\n1password.exe\nbitwarden.exe\nlastpass.exe'


class ResCompany(models.Model):
    """Tenant-wide limits for screen capture and camera sessions. Both master switches are OFF:
    even an owner cannot turn either on for a computer until the company allows it here."""

    _inherit = 'res.company'

    sg_cap_shot_enabled = fields.Boolean(
        string='Allow screen capture', default=False,
        help='Master switch. When off, no computer of this company is ever given a screen-capture '
             'permission, whatever its own setting says.')
    sg_cap_shot_default_interval = fields.Integer(
        string='Default capture interval (seconds)', default=cl.SHOT_DEFAULT_INTERVAL,
        help='Used by computers that have no interval of their own.')
    sg_cap_shot_min_interval = fields.Integer(
        string='Shortest allowed interval (seconds)', default=300,
        help='No computer can be set to capture more often than this. At least 60.')
    sg_cap_shot_dimension = fields.Integer(
        string='Longest picture side (pixels)', default=cl.SHOT_DEFAULT_DIMENSION,
        help='The agent scales the picture down to this. 640-2560.')
    sg_cap_shot_quality = fields.Integer(
        string='JPEG quality', default=cl.SHOT_DEFAULT_QUALITY, help='30-85. Lower = smaller, blurrier.')
    sg_cap_shot_daily_cap = fields.Integer(
        string='Maximum pictures per computer per day', default=200,
        help='The server refuses more than this per computer per day.')
    sg_cap_shot_retention_days = fields.Integer(
        string='Keep pictures (days)', default=30,
        help='Pictures are deleted automatically after this many days. The employee is told the '
             'same number.')
    sg_cap_shot_skip_processes = fields.Text(
        string='Never capture while these programs are in front', default=DEFAULT_SKIP,
        help='One program (executable file name) per line, e.g. a password manager or online '
             'banking client. Enforced on the computer; the capture is simply not taken.')
    sg_cap_camera_enabled = fields.Boolean(
        string='Allow camera sessions', default=False,
        help='Master switch. A camera session always needs an owner\'s written request AND the '
             'employee\'s consent on the computer, and shows a visible indicator.')
    sg_cap_camera_max_seconds = fields.Integer(
        string='Longest camera session (seconds)', default=cl.CAMERA_DEFAULT_SECONDS,
        help='30-3600. The agent ends the session by itself when this is reached.')

    @api.constrains('sg_cap_shot_default_interval', 'sg_cap_shot_min_interval',
                    'sg_cap_shot_dimension', 'sg_cap_shot_quality', 'sg_cap_shot_daily_cap',
                    'sg_cap_shot_retention_days', 'sg_cap_shot_skip_processes',
                    'sg_cap_camera_max_seconds')
    def _check_sg_cap(self):
        for c in self:
            if not cl.SHOT_MIN_INTERVAL <= c.sg_cap_shot_min_interval <= cl.SHOT_MAX_INTERVAL:
                raise ValidationError(_('The shortest capture interval must be between 60 seconds '
                                        'and one day.'))
            if not c.sg_cap_shot_min_interval <= c.sg_cap_shot_default_interval <= cl.SHOT_MAX_INTERVAL:
                raise ValidationError(_('The default capture interval must be between the '
                                        'shortest interval and one day.'))
            if not cl.SHOT_DIMENSION_RANGE[0] <= c.sg_cap_shot_dimension <= cl.SHOT_DIMENSION_RANGE[1]:
                raise ValidationError(_('The picture size must be between %s and %s pixels.',
                                        *cl.SHOT_DIMENSION_RANGE))
            if not cl.SHOT_QUALITY_RANGE[0] <= c.sg_cap_shot_quality <= cl.SHOT_QUALITY_RANGE[1]:
                raise ValidationError(_('The JPEG quality must be between %s and %s.',
                                        *cl.SHOT_QUALITY_RANGE))
            if not 1 <= c.sg_cap_shot_daily_cap <= 2000:
                raise ValidationError(_('The daily picture limit must be between 1 and 2000.'))
            if not 1 <= c.sg_cap_shot_retention_days <= 3650:
                raise ValidationError(_('Picture retention must be between 1 and 3650 days.'))
            if not cl.CAMERA_MIN_SECONDS <= c.sg_cap_camera_max_seconds <= cl.CAMERA_MAX_SECONDS:
                raise ValidationError(_('A camera session lasts between %s and %s seconds.',
                                        cl.CAMERA_MIN_SECONDS, cl.CAMERA_MAX_SECONDS))
            _good, bad = cl.parse_process_text(c.sg_cap_shot_skip_processes)
            if bad:
                raise ValidationError(_('Not a program file name: %s', ', '.join(bad[:5])))

    def write(self, vals):
        watched = [f for f in vals if f.startswith('sg_cap_')]
        before = {c.id: {f: c[f] for f in watched} for c in self} if watched else {}
        res = super().write(vals)
        if watched and not self.env.context.get('sg_cap_no_audit'):
            audit = self.env['secure.guard.capture.audit']
            for c in self:
                changed = {f: c[f] for f in watched if c[f] != before[c.id][f]}
                if changed:
                    audit.record(
                        c, 'settings_changed', actor_type='user', actor_user=self.env.user,
                        note=', '.join(sorted(changed)),
                        details={'changed': {k: (v if not isinstance(v, str) else v[:200])
                                             for k, v in changed.items()}})
                    if any(f in changed for f in ('sg_cap_shot_enabled', 'sg_cap_camera_enabled')):
                        # A master switch going off takes effect for every computer at once.
                        self.env['secure.guard.device'].sudo().search(
                            [('company_id', '=', c.id)])._cap_enforce_permissions()
        return res

    def _sg_cap_skip_list(self):
        self.ensure_one()
        return cl.parse_process_text(self.sg_cap_shot_skip_processes)[0]
