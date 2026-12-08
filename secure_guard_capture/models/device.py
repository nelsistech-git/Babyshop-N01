# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from . import capture_logic as cl

# toggle field -> policy category
TOGGLES = {'cap_screenshot': 'screenshot', 'cap_camera': 'camera'}
SYSTEM_FIELDS = {'cap_last_screenshot_at'}
SETTING_FIELDS = set(TOGGLES) | {'cap_screenshot_interval_min'}


class SecureGuardDevice(models.Model):
    _inherit = 'secure.guard.device'

    cap_screenshot = fields.Boolean(
        string='Screen capture', tracking=True,
        help='Take pictures of the screen at the interval below, with a notification each time. '
             'Only effective when the company allows screen capture and the employee notice is '
             'acknowledged.')
    cap_screenshot_interval_min = fields.Integer(
        string='Capture every (minutes)', tracking=True,
        help='0 = the company default. Never more often than the company minimum.')
    cap_camera = fields.Boolean(
        string='Camera sessions may be requested', tracking=True,
        help='Allows an owner to ASK for a camera session. Each session still needs the '
             'employee\'s consent on the computer and shows a visible indicator.')
    cap_last_screenshot_at = fields.Datetime(string='Last screenshot received', readonly=True)
    cap_screenshot_interval_effective = fields.Integer(
        string='Effective interval (seconds)', compute='_compute_cap_effective')
    cap_screenshot_state = fields.Char(string='Screen capture is', compute='_compute_cap_effective')
    cap_camera_state = fields.Char(string='Camera is', compute='_compute_cap_effective')
    screenshot_ids = fields.One2many('secure.guard.screenshot', 'device_id', readonly=True,
                                     groups='secure_guard_capture.group_capture_reviewer')
    screenshot_count = fields.Integer(compute='_compute_cap_counts',
                                      groups='secure_guard_capture.group_capture_reviewer')
    camera_session_ids = fields.One2many('secure.guard.camera.session', 'device_id', readonly=True)
    camera_open_count = fields.Integer(compute='_compute_cap_counts')

    # ------------------------------------------------------------------ rules
    def _cap_interval_seconds(self):
        self.ensure_one()
        company = self.company_id.sudo()
        return cl.clamp_interval(self.cap_screenshot_interval_min * 60,
                                 company.sg_cap_shot_default_interval,
                                 company.sg_cap_shot_min_interval)

    def _cap_company_allows(self, cat):
        company = self.company_id.sudo()
        return bool(company.sg_cap_shot_enabled if cat == 'screenshot' else company.sg_cap_camera_enabled)

    @api.depends('cap_screenshot', 'cap_camera', 'cap_screenshot_interval_min', 'state',
                 'company_id.sg_cap_shot_enabled', 'company_id.sg_cap_camera_enabled',
                 'company_id.sg_cap_shot_default_interval', 'company_id.sg_cap_shot_min_interval',
                 'mon_notice_acked_version')
    def _compute_cap_effective(self):
        for rec in self:
            rec.cap_screenshot_interval_effective = rec._cap_interval_seconds()
            enabled = rec._monitor_enabled_options() if rec.state == 'approved' else {}
            rec.cap_screenshot_state = (
                _('ACTIVE') if 'screenshot' in enabled else
                _('permitted but not active (company switch, notice or acknowledgement)')
                if rec.cap_screenshot else _('off'))
            rec.cap_camera_state = (
                _('requests possible') if 'camera' in enabled else
                _('permitted but not active (company switch, notice or acknowledgement)')
                if rec.cap_camera else _('off'))

    def _compute_cap_counts(self):
        Shot = self.env['secure.guard.screenshot'].sudo()
        Cam = self.env['secure.guard.camera.session'].sudo()
        for rec in self:
            rec.screenshot_count = Shot.search_count([('device_id', '=', rec.id)]) \
                if self.env.user.has_group('secure_guard_capture.group_capture_reviewer') else 0
            rec.camera_open_count = Cam.search_count(
                [('device_id', '=', rec.id), ('state', 'in', ('requested', 'offered', 'active'))])

    # ------------------------------------------------------------------ permissions -> policy
    def _mon_toggles(self):
        t = super()._mon_toggles()
        t['screenshot'] = bool(self.cap_screenshot and self._cap_company_allows('screenshot'))
        t['camera'] = bool(self.cap_camera and self._cap_company_allows('camera'))
        return t

    def _mon_options(self):
        opts = super()._mon_options()
        company = self.company_id.sudo()
        opts['screenshot'] = cl.screenshot_options(
            self._cap_interval_seconds(), company.sg_cap_shot_dimension,
            company.sg_cap_shot_quality, company._sg_cap_skip_list())
        opts['camera'] = cl.camera_options(company.sg_cap_camera_max_seconds)
        return opts

    # ------------------------------------------------------------------ guarded writes
    def write(self, vals):
        if not self.env.su:
            if SYSTEM_FIELDS & set(vals):
                raise AccessError(_('This field is managed by the system.'))
            changing = SETTING_FIELDS & set(vals)
            if changing:
                # Switching something ON (or changing how often) is an owner decision; a manager
                # can only reduce what a computer is allowed to do.
                grants = any(
                    (f in TOGGLES and vals[f] and not rec[f])
                    or (f == 'cap_screenshot_interval_min' and vals[f] != rec[f])
                    for f in changing for rec in self)
                self._require_level('owner' if grants else 'manager')
        watched = SETTING_FIELDS & set(vals)
        before = {r.id: {f: r[f] for f in watched} for r in self} if watched else {}
        res = super().write(vals)
        for rec in self if watched else ():
            changed = {f: rec[f] for f in watched if rec[f] != before[rec.id][f]}
            if not changed:
                continue
            labels = ', '.join('%s: %s' % (rec._fields[f].string, (_('on') if v else _('off'))
                                           if isinstance(v, bool) else v)
                               for f, v in sorted(changed.items()))
            self.env['secure.guard.device.log'].record(
                rec, 'monitoring_changed', actor_type='user', actor_user=self.env.user,
                note=labels, details={'changed': {TOGGLES.get(f, f): v for f, v in changed.items()}})
            self.env['secure.guard.capture.audit'].record(
                rec, 'permission_changed', actor_type='user', actor_user=self.env.user,
                note=labels, details={'changed': {TOGGLES.get(f, f): v for f, v in changed.items()}})
        if watched:
            self._cap_enforce_permissions()
        return res

    def _cap_enforce_permissions(self):
        """A permission that is no longer in force closes whatever depended on it: pending and open
        camera sessions are ended at once (the computer learns it on its next poll and also loses
        the 'camera' category in its signed policy)."""
        for rec in self:
            if rec.state == 'approved' and 'camera' in rec._monitor_enabled_options():
                continue
            rec.camera_session_ids.sudo()._close_open('policy', _('The camera permission was withdrawn.'))

    def _apply_transition(self, action, target, reason):
        res = super()._apply_transition(action, target, reason)
        if target in ('suspended', 'revoked'):
            self.sudo().camera_session_ids._close_open(
                'revoked', _('The computer was %s.', _('suspended') if target == 'suspended' else _('revoked')))
        return res

    def action_mon_disable_all(self):
        res = super().action_mon_disable_all()
        self.write({f: False for f in TOGGLES})
        return res

    # ------------------------------------------------------------------ actions
    def action_open_camera_request(self):
        self.ensure_one()
        self._require_level('owner')
        return {
            'type': 'ir.actions.act_window', 'res_model': 'secure.guard.camera.request.wizard',
            'view_mode': 'form', 'target': 'new',
            'context': {'default_device_id': self.id,
                        'default_seconds': min(cl.CAMERA_DEFAULT_SECONDS,
                                               self.company_id.sudo().sg_cap_camera_max_seconds)},
        }

    def action_open_screenshots(self):
        self.ensure_one()
        if not self.env.user.has_group('secure_guard_capture.group_capture_reviewer'):
            raise AccessError(_('Only screenshot reviewers can open screenshots.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Screenshots'),
            'res_model': 'secure.guard.screenshot', 'view_mode': 'tree,form',
            'domain': [('device_id', '=', self.id)],
        }

    def action_open_camera_sessions(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Camera sessions'),
            'res_model': 'secure.guard.camera.session', 'view_mode': 'tree,form',
            'domain': [('device_id', '=', self.id)],
        }

    def action_delete_all_screenshots(self):
        """Owner action: remove every stored picture of this computer (e.g. when the employee leaves)."""
        self.ensure_one()
        self._require_level('owner')
        count = self.env['secure.guard.screenshot'].sudo().search(
            [('device_id', '=', self.id)])._delete_logged(
                actor=self.env.user, reason=_('All screenshots of this computer were deleted by an owner.'))
        if not count:
            raise UserError(_('There are no screenshots of this computer.'))
        return True
