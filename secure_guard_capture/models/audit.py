# -*- coding: utf-8 -*-
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.secure_guard_license.models import crypto

EVENTS = [
    ('permission_changed', 'Computer permission changed'),
    ('settings_changed', 'Company capture settings changed'),
    ('screenshot_viewed', 'Screenshot viewed'),
    ('screenshot_deleted', 'Screenshot deleted by a person'),
    ('screenshots_purged', 'Screenshots deleted by the retention job'),
    ('camera_blocked', 'Camera session refused (not permitted)'),
    ('camera_requested', 'Camera session requested'),
    ('camera_offered', 'Camera request shown to the employee'),
    ('camera_started', 'Camera session started (employee consented)'),
    ('camera_declined', 'Employee declined the camera session'),
    ('camera_ended', 'Camera session ended'),
    ('camera_expired', 'Camera request expired unanswered'),
    ('camera_cancelled', 'Camera request cancelled'),
]
ACTOR_TYPES = [('user', 'Administrator'), ('employee', 'Employee on the computer'),
               ('system', 'System')]


class SecureGuardCaptureAudit(models.Model):
    """Append-only, hash-chained audit trail of everything about screenshots and the camera.

    One chain per company (so deleting a row anywhere breaks it). Rows are created by code only
    and cannot be changed or deleted through the ORM; each stores
    SHA-256(prev_hash | canonical content). ``actor_name`` is a snapshot, so the record of WHO
    asked for a camera session survives the user's later renaming or removal.
    Very frequent events (one row per received screenshot) are deliberately NOT chained here:
    the screenshot rows are themselves the record and a chain lock per upload would serialise
    every computer of the company.
    """

    _name = 'secure.guard.capture.audit'
    _description = 'Secure Guard Capture Audit Log'
    _order = 'id desc'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True,
                                 ondelete='restrict')
    device_id = fields.Many2one('secure.guard.device', readonly=True, index=True,
                                ondelete='restrict')
    employee_id = fields.Many2one('hr.employee', readonly=True, ondelete='set null',
                                  help='Employee assigned to the computer at that time.')
    session_id = fields.Many2one('secure.guard.camera.session', readonly=True, index=True,
                                 ondelete='restrict')
    event = fields.Selection(EVENTS, required=True, readonly=True, index=True)
    at = fields.Datetime(string='Date', required=True, readonly=True, index=True)
    actor_type = fields.Selection(ACTOR_TYPES, required=True, readonly=True)
    actor_user_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    actor_name = fields.Char(string='Who', readonly=True,
                             help='Name of the administrator (or the computer account) at that time.')
    ip = fields.Char(string='IP address', readonly=True)
    note = fields.Text(readonly=True)
    details = fields.Text(readonly=True, help='JSON with structured values.')
    prev_hash = fields.Char(readonly=True)
    row_hash = fields.Char(readonly=True)

    def write(self, vals):
        raise AccessError(_('Audit entries are immutable.'))

    def unlink(self):
        raise AccessError(_('Audit entries cannot be deleted.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Audit entries are written by the system only.'))
        return super().create(vals_list)

    @staticmethod
    def _row_material(company_id, device_id, session_id, event, at, actor_type, actor_user_id,
                      actor_name, ip, note, details):
        return crypto.canonical_json({
            'company': company_id, 'device': device_id or 0, 'session': session_id or 0,
            'event': event, 'at': at, 'actor_type': actor_type, 'actor_user': actor_user_id or 0,
            'actor_name': actor_name or '', 'ip': ip or '', 'note': note or '',
            'details': details or '',
        })

    @api.model
    def record(self, subject, event, actor_type='system', actor_user=None, actor_name=None,
               ip=None, note=None, details=None, device=None, session=None):
        """Append one entry. ``subject`` is a res.company (or a device, whose company is used)."""
        company = subject if subject._name == 'res.company' else subject.company_id
        if subject._name == 'secure.guard.device':
            device = subject
        company = company.sudo()
        # Serialise per company so the chain cannot fork.
        self.env.cr.execute('SELECT id FROM res_company WHERE id = %s FOR UPDATE', [company.id])
        self.env.cr.execute(
            'SELECT row_hash FROM secure_guard_capture_audit WHERE company_id = %s '
            'ORDER BY id DESC LIMIT 1', [company.id])
        row = self.env.cr.fetchone()
        prev = row[0] if row else ''
        at = fields.Datetime.to_string(fields.Datetime.now().replace(microsecond=0))
        name = actor_name or (actor_user.name if actor_user else None)
        details_json = json.dumps(details, sort_keys=True, separators=(',', ':'),
                                  default=str) if details else ''
        material = self._row_material(
            company.id, device.id if device else 0, session.id if session else 0, event, at,
            actor_type, actor_user.id if actor_user else 0, name, ip, note, details_json)
        return self.sudo().create({
            'company_id': company.id, 'device_id': device.id if device else False,
            'employee_id': device.sudo().employee_id.id if device else False,
            'session_id': session.id if session else False, 'event': event, 'at': at,
            'actor_type': actor_type, 'actor_user_id': actor_user.id if actor_user else False,
            'actor_name': name or False, 'ip': ip or False, 'note': note or False,
            'details': details_json or False, 'prev_hash': prev,
            'row_hash': crypto.sha256_hex(prev + '|' + material),
        })

    @api.model
    def _verify_chain_for(self, company):
        """-> (ok, first_bad_id)."""
        prev = ''
        for row in self.sudo().search([('company_id', '=', company.id)], order='id asc'):
            material = self._row_material(
                company.id, row.device_id.id, row.session_id.id, row.event,
                fields.Datetime.to_string(row.at), row.actor_type, row.actor_user_id.id,
                row.actor_name, row.ip, row.note, row.details)
            if row.prev_hash != prev or row.row_hash != crypto.sha256_hex(prev + '|' + material):
                return False, row.id
            prev = row.row_hash
        return True, None

    @api.model
    def action_verify_chain(self):
        ok, bad = self._verify_chain_for(self.env.company)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _('Capture audit log'), 'sticky': not ok,
                       'type': 'success' if ok else 'danger',
                       'message': _('The log is intact.') if ok else _(
                           'The log was altered: the chain breaks at entry %s.', bad)},
        }
