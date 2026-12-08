# -*- coding: utf-8 -*-
"""Upload many reference photos of an employee at once (for face attendance and camera tracking)."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_ALLOWED_GROUPS = ('hr_attendance.group_hr_attendance_officer', 'cctv_management.group_cctv_hr_manager',
                   'cctv_management.group_cctv_security_manager', 'cctv_management.group_cctv_admin')


class CctvPersonFaceUpload(models.TransientModel):
    _name = 'cctv.person.face.upload'
    _description = 'Upload several face photos'

    person_id = fields.Many2one('cctv.person', string='Face Database Entry')
    employee_id = fields.Many2one('hr.employee', string='Employee')
    attachment_ids = fields.Many2many('ir.attachment', 'cctv_face_upload_att_rel', 'wizard_id', 'attachment_id',
                                      string='Photos')
    label = fields.Char(string='Label (optional)', help='Added to each photo name, e.g. "office", "with glasses".')
    first_is_main = fields.Boolean(string='Use the first photo as main photo if there is none', default=True)
    existing_count = fields.Integer(compute='_compute_limits')
    max_photos = fields.Integer(compute='_compute_limits')
    max_mb = fields.Integer(compute='_compute_limits')

    @api.model
    def _open(self, person=None, employee=None):
        self._check_access()
        ctx = {'default_person_id': person.id if person else False,
               'default_employee_id': (employee.id if employee else person.employee_id.id if person else False)}
        return {'type': 'ir.actions.act_window', 'name': _('Upload face photos'), 'res_model': self._name,
                'view_mode': 'form', 'target': 'new', 'context': ctx}

    @api.model
    def _check_access(self):
        if not any(self.env.user.has_group(g) for g in _ALLOWED_GROUPS):
            raise AccessError(_('Only HR attendance officers, HR / security managers and administrators may change face photos.'))

    @api.depends('person_id', 'employee_id')
    def _compute_limits(self):
        cfg = self.env['cctv.attendance.config']
        for rec in self:
            person = rec._person(create=False)
            rec.existing_count = len(person.face_image_ids) if person else 0
            rec.max_photos = cfg.param('max_extra_photos')
            rec.max_mb = cfg.param('max_photo_mb')

    def _person(self, create=True):
        self.ensure_one()
        if self.person_id:
            return self.person_id
        emp = self.employee_id
        if not emp:
            return self.env['cctv.person']
        Person = self.env['cctv.person'].sudo().with_context(active_test=False)
        person = Person.search([('employee_id', '=', emp.id), ('person_type', '=', 'employee')], limit=1)
        if not person and create:
            person = Person.create({'name': emp.name, 'person_type': 'employee', 'employee_id': emp.id,
                                    'company_id': emp.company_id.id or self.env.company.id})
        return person

    def action_upload(self):
        self.ensure_one()
        self._check_access()
        if not (self.person_id or self.employee_id):
            raise UserError(_('Choose an employee.'))
        if not self.attachment_ids:
            raise UserError(_('Add at least one photo first.'))
        person = self._person().sudo()
        entries = [{'name': att.name, 'datas': att.datas} for att in self.attachment_ids.sudo()]
        ok, skipped = person._add_face_photos(entries, label=self.label, first_is_main=self.first_is_main)
        self.attachment_ids.sudo().unlink()
        msg = _('%s photo(s) added for %s.') % (ok, person.name)
        if skipped:
            msg += '\n' + _('Skipped %s:') % len(skipped) + '\n' + '\n'.join(skipped[:8])
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('Face photos'), 'message': msg, 'type': 'warning' if skipped else 'success',
                           'sticky': bool(skipped), 'next': {'type': 'ir.actions.act_window_close'}}}
