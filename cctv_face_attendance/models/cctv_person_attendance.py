# -*- coding: utf-8 -*-
import base64
import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


def is_real_photo(b64_value):
    """True for JPEG / PNG / WEBP / GIF data. Odoo's auto-generated SVG avatar is NOT a photo."""
    if not b64_value:
        return False
    try:
        head = base64.b64decode(b64_value[:96] if isinstance(b64_value, (bytes, str)) else b'')[:12]
    except Exception:
        return False
    return head[:3] == b'\xff\xd8\xff' or head[:8] == b'\x89PNG\r\n\x1a\n' \
        or (head[:4] == b'RIFF' and head[8:12] == b'WEBP') or head[:4] == b'GIF8'


class CctvPersonFaceImage(models.Model):
    _name = 'cctv.person.face.image'
    _description = 'Extra reference photo for face recognition'
    _order = 'sequence, id'

    person_id = fields.Many2one('cctv.person', required=True, ondelete='cascade', index=True)
    name = fields.Char(help='e.g. "with glasses", "side angle"')
    image = fields.Binary(required=True, attachment=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    filename = fields.Char(help='Original file name when uploaded in bulk.')
    sha1 = fields.Char(readonly=True, index=True, copy=False, help='Fingerprint used to skip the same photo uploaded twice.')
    employee_id = fields.Many2one(related='person_id.employee_id', store=True, index=True)

    @api.constrains('image')
    def _check_real_photo(self):
        for rec in self:
            if rec.image and not is_real_photo(rec.image):
                raise ValidationError(_('"%s" is not a JPEG / PNG / WEBP photo.') % (rec.name or rec.filename or ''))

    def _bump(self):
        self.env['cctv.attendance.config'].bump_version()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('image') and not vals.get('sha1'):
                try:
                    vals['sha1'] = hashlib.sha1(base64.b64decode(vals['image'])).hexdigest()
                except Exception:
                    pass
        recs = super().create(vals_list)
        recs._bump()           # the face service reloads its gallery on the next poll
        return recs

    def write(self, vals):
        if vals.get('image') and 'sha1' not in vals:
            try:
                vals = dict(vals, sha1=hashlib.sha1(base64.b64decode(vals['image'])).hexdigest())
            except Exception:
                pass
        res = super().write(vals)
        if {'image', 'active', 'person_id'} & set(vals):
            self._bump()
        return res

    def unlink(self):
        res = super().unlink()
        self.env['cctv.attendance.config'].bump_version()
        return res

    def action_make_primary(self):
        """Use this photo as the person's main face photo (the old main photo is kept as an extra photo)."""
        self.ensure_one()
        person = self.person_id.sudo()
        old = person.photo
        person.photo = self.image
        if old and is_real_photo(old):
            self.sudo().image = old
            self.name = (self.name or '') + ' (previous main)'
        return True


class CctvPersonAttendance(models.Model):
    _inherit = 'cctv.person'

    attendance_enabled = fields.Boolean(
        string='Face Attendance', default=True,
        help='Untick to exclude this employee from automatic face attendance.')
    face_image_ids = fields.One2many('cctv.person.face.image', 'person_id', string='Extra Photos')
    attendance_enroll_state = fields.Selection([
        ('unknown', 'Not checked yet'), ('ok', 'Ready'),
        ('no_face', 'No face found in photo'), ('low_quality', 'Photo too small / blurry'),
        ('multiple', 'Several faces in photo'), ('no_photo', 'No photo'),
    ], default='unknown', string='Enrolment Status', readonly=True, copy=False)
    attendance_enroll_note = fields.Char(readonly=True, copy=False)
    attendance_enroll_checked = fields.Datetime(readonly=True, copy=False)
    attendance_photo_count = fields.Integer(compute='_compute_attendance_photo_count', string='Photos')
    attendance_punch_count = fields.Integer(compute='_compute_attendance_punch_count')

    @api.depends('photo', 'face_image_ids', 'employee_id.image_1920')
    def _compute_attendance_photo_count(self):
        for rec in self:
            rec.attendance_photo_count = len(rec._attendance_gallery_images())

    def _compute_attendance_punch_count(self):
        counts = {}
        if self.ids:
            for person, n in self.env['cctv.attendance.punch'].sudo()._read_group(
                    [('person_id', 'in', self.ids)], ['person_id'], ['__count']):
                counts[person.id] = n
        for rec in self:
            rec.attendance_punch_count = counts.get(rec.id, 0)

    # ------------------------------------------------------------------ eligibility & gallery
    def _attendance_ineligible_reason(self):
        """'' when this person may be punched by face, else why not."""
        self.ensure_one()
        cfg = self.env['cctv.attendance.config']
        emp = self.employee_id
        if not self.active:
            return _('person is archived')
        if self.person_type != 'employee' or not emp:
            return _('person is not linked to an employee')
        if not emp.active:
            return _('employee is archived')
        if not self.attendance_enabled:
            return _('face attendance is switched off for this person')
        if self.biometric_purged:
            return _('biometric data was erased')
        if cfg.param('require_consent') and not self.biometric_consent:
            return _('no biometric consent recorded')
        return ''

    def _binary_version(self, record, field):
        """Stable change marker for a binary field (attachment checksum, else write date)."""
        att = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', record._name), ('res_id', '=', record.id), ('res_field', '=', field)], limit=1)
        return att.checksum or str(record.write_date)

    def _attendance_gallery_images(self):
        """[{'key','kind','id'}] reference photos of this person, used by the face service."""
        self.ensure_one()
        out = []
        if is_real_photo(self.photo):
            out.append({'kind': 'person', 'id': self.id,
                        'key': 'person:%s:%s' % (self.id, self._binary_version(self, 'photo'))})
        for img in self.face_image_ids.filtered(lambda i: i.active and is_real_photo(i.image)):
            out.append({'kind': 'face', 'id': img.id,
                        'key': 'face:%s:%s' % (img.id, self._binary_version(img, 'image'))})
        emp = self.employee_id
        if emp and is_real_photo(emp.image_1920) and not self.env['cctv.attendance.config'].param('skip_employee_photo'):
            out.append({'kind': 'employee', 'id': emp.id,
                        'key': 'employee:%s:%s' % (emp.id, self._binary_version(emp, 'image_1920'))})
        return out

    def _add_face_photos(self, entries, label=None, first_is_main=True):
        """entries: [{'name': 'a.jpg', 'datas': <base64>}]. Returns (added, [skipped reasons]).
        One place for the rules, used by the Odoo upload wizard and the mobile app."""
        self.ensure_one()
        person = self.sudo()
        cfg = self.env['cctv.attendance.config']
        max_total, max_bytes = cfg.param('max_extra_photos'), cfg.param('max_photo_mb') * 1024 * 1024
        have = {i.sha1 for i in person.face_image_ids if i.sha1}
        have |= {hashlib.sha1(base64.b64decode(i.image)).hexdigest() for i in person.face_image_ids if i.image and not i.sha1}
        room = max(max_total - len(person.face_image_ids), 0)
        main_missing = not is_real_photo(person.photo)
        ok, skipped = 0, []
        Image = self.env['cctv.person.face.image'].sudo()
        for ent in entries or []:
            name = ent.get('name') or _('photo')
            datas = ent.get('datas') or b''
            try:
                raw = base64.b64decode(datas)
            except Exception:
                raw = b''
            if not raw or not is_real_photo(datas):
                skipped.append(_('%s: not a JPEG / PNG / WEBP photo') % name)
                continue
            if len(raw) > max_bytes:
                skipped.append(_('%s: larger than %s MB') % (name, max_bytes // 1024 // 1024))
                continue
            digest = hashlib.sha1(raw).hexdigest()
            if digest in have:
                skipped.append(_('%s: same photo already uploaded') % name)
                continue
            if main_missing and first_is_main:
                person.photo = datas
                main_missing = False
                have.add(digest)
                ok += 1
                continue
            if room <= 0:
                skipped.append(_('%s: limit of %s extra photos reached') % (name, max_total))
                continue
            stem = name.rsplit('.', 1)[0] if '.' in name else name
            Image.create({'person_id': person.id, 'image': datas, 'filename': name,
                          'name': ('%s - %s' % (label, stem)) if label else stem,
                          'sequence': 10 + len(person.face_image_ids)})
            have.add(digest)
            room -= 1
            ok += 1
        if ok:
            person.write({'attendance_enroll_state': 'unknown', 'attendance_enroll_note': False})
        return ok, skipped

    @api.model
    def api_add_face_photos(self, employee_id, entries, label=None):
        """RPC for the mobile app: add many photos to an employee (face entry created if missing).
        Same permission rule as the Odoo upload screen."""
        self.env['cctv.person.face.upload']._check_access()
        emp = self.env['hr.employee'].browse(int(employee_id)).exists()
        if not emp:
            raise UserError(_('Employee not found.'))
        wiz = self.env['cctv.person.face.upload'].new({'employee_id': emp.id})
        person = wiz._person()
        ok, skipped = person._add_face_photos(entries, label=label)
        return {'added': ok, 'skipped': skipped, 'person_id': person.id}

    def action_upload_face_photos(self):
        """Open the multi-photo upload for this person."""
        self.ensure_one()
        return self.env['cctv.person.face.upload']._open(person=self)

    def action_open_face_gallery(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Face photos - %s', self.name),
                'res_model': 'cctv.person.face.image', 'view_mode': 'kanban,tree,form',
                'domain': [('person_id', '=', self.id)], 'context': {'default_person_id': self.id, 'active_test': False}}

    def action_open_attendance_punches(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Punches - %s', self.name),
            'res_model': 'cctv.attendance.punch', 'view_mode': 'tree,form',
            'domain': [('person_id', '=', self.id)],
        }

    def write(self, vals):
        res = super().write(vals)
        if {'photo', 'attendance_enabled', 'employee_id', 'active', 'face_image_ids',
                'biometric_consent', 'biometric_purged', 'person_type'} & set(vals):
            self.env['cctv.attendance.config'].bump_version()
        return res
