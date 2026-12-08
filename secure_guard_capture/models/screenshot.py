# -*- coding: utf-8 -*-
import base64
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.secure_guard_license.models import crypto as lic_crypto

from . import capture_crypto, capture_logic as cl

_logger = logging.getLogger(__name__)
REVIEWER = 'secure_guard_capture.group_capture_reviewer'


def _key():
    """Screenshot encryption key (derived from the server secret; raises KeyConfigError when the
    secret is missing - the upload is then refused, never stored in clear)."""
    return capture_crypto.derive_key(lic_crypto.load_secret('SG_FIELD_ENCRYPTION_KEY'))


class SecureGuardScreenshot(models.Model):
    """One authorised screen capture. Encrypted at rest, immutable, tenant-isolated, deleted
    automatically after the company's retention period, and every viewing is audited."""

    _name = 'secure.guard.screenshot'
    _description = 'Secure Guard Screenshot'
    _order = 'captured_at desc, id desc'

    device_id = fields.Many2one('secure.guard.device', required=True, readonly=True,
                                ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', related='device_id.company_id', store=True,
                                 index=True)
    employee_id = fields.Many2one('hr.employee', readonly=True, index=True,
                                  help='Employee assigned to the computer when the picture was taken.')
    department_id = fields.Many2one('hr.department', readonly=True)
    office_id = fields.Many2one('secure.guard.office', readonly=True)
    capture_uid = fields.Char(string='Capture ID', required=True, readonly=True, index=True)
    captured_at = fields.Datetime(required=True, readonly=True, index=True)
    received_at = fields.Datetime(readonly=True)
    width = fields.Integer(readonly=True)
    height = fields.Integer(readonly=True)
    size_bytes = fields.Integer(string='Size (bytes)', readonly=True)
    sha256 = fields.Char(string='SHA-256', readonly=True)
    expires_at = fields.Datetime(string='Deleted on', required=True, readonly=True, index=True)
    # Ciphertext only (AES-256-GCM, see capture_crypto). Not readable by anyone but a reviewer, and
    # even then only through the audited viewer route.
    image_enc = fields.Binary(attachment=True, readonly=True, prefetch=False,
                              groups='secure_guard_capture.group_capture_reviewer')
    view_count = fields.Integer(readonly=True)
    last_viewed_at = fields.Datetime(readonly=True)
    last_viewed_by = fields.Many2one('res.users', readonly=True, ondelete='set null')

    _sql_constraints = [
        ('device_capture_uniq', 'unique(device_id, capture_uid)', 'This capture was already received.'),
    ]

    # ------------------------------------------------------------------ guards
    def write(self, vals):
        if not self.env.su:
            raise AccessError(_('Screenshots are written by the system only.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise AccessError(_('Use the Delete button: deletions are audited.'))
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Screenshots are written by the system only.'))
        return super().create(vals_list)

    # ------------------------------------------------------------------ storing
    @api.model
    def _store(self, device, clean, now):
        """Encrypt and store one validated capture -> the new record. ``device`` is sudo."""
        company = device.company_id.sudo()
        blob = capture_crypto.seal(
            _key(), clean['raw'],
            capture_crypto.aad_for(company.id, device.id, clean['capture_id']))
        return self.sudo().create({
            'device_id': device.id, 'capture_uid': clean['capture_id'],
            'captured_at': clean['captured_at'], 'received_at': now,
            'employee_id': device.employee_id.id or False,
            'department_id': device.department_id.id or False,
            'office_id': device.office_id.id or False,
            'width': clean['width'], 'height': clean['height'], 'size_bytes': len(clean['raw']),
            'sha256': clean['sha256'],
            'expires_at': cl.expires_at(now, company.sg_cap_shot_retention_days),
            'image_enc': base64.b64encode(blob),
        })

    # ------------------------------------------------------------------ viewing (audited)
    def _open_image(self, ip=None):
        """Decrypt ONE screenshot for the current user and write the audit entry first.
        -> (bytes, 'image/jpeg'). Raises AccessError for anyone but a reviewer of that company."""
        self.ensure_one()
        user = self.env.user
        if not user.has_group(REVIEWER):
            raise AccessError(_('Only screenshot reviewers can open screenshots.'))
        rec = self.sudo()
        # Record rules: the user must be able to read the row (own companies only).
        self.check_access_rights('read')
        self.check_access_rule('read')
        self.env['secure.guard.capture.audit'].record(
            rec.device_id, 'screenshot_viewed', actor_type='user', actor_user=user, ip=ip,
            note=rec.capture_uid, details={'capture': rec.capture_uid, 'captured_at': str(rec.captured_at)})
        rec.write({'view_count': rec.view_count + 1, 'last_viewed_at': fields.Datetime.now(),
                   'last_viewed_by': user.id})
        blob = base64.b64decode(rec.image_enc or b'')
        raw = capture_crypto.unseal(
            _key(), blob, capture_crypto.aad_for(rec.company_id.id, rec.device_id.id, rec.capture_uid))
        return raw, 'image/jpeg'

    def action_view(self):
        self.ensure_one()
        if not self.env.user.has_group(REVIEWER):
            raise AccessError(_('Only screenshot reviewers can open screenshots.'))
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': '/secure_guard/capture/screenshot/%d' % self.id}

    # ------------------------------------------------------------------ deleting
    def _delete_logged(self, actor, reason):
        """Delete with an audit entry per computer. Returns how many were removed."""
        recs = self.sudo()
        per_device = {}
        for r in recs:
            per_device.setdefault(r.device_id, []).append(r.capture_uid)
        for device, uids in per_device.items():
            self.env['secure.guard.capture.audit'].record(
                device, 'screenshot_deleted', actor_type='user' if actor else 'system',
                actor_user=actor or None, note=reason,
                details={'count': len(uids), 'captures': uids[:50]})
        count = len(recs)
        recs.unlink()
        return count

    def action_delete(self):
        if not self.env.user.has_group(REVIEWER) or not self.env.user.has_group(
                'secure_guard_device.group_device_owner'):
            raise AccessError(_('Only a device owner who is also a screenshot reviewer can delete screenshots.'))
        self._delete_logged(self.env.user, _('Deleted by %s.', self.env.user.name))
        return {'type': 'ir.actions.act_window_close'}

    @api.model
    def _cron_purge(self, batch=500):
        """Delete pictures past their retention date. One audit entry per company and run."""
        now = fields.Datetime.now()
        while True:
            old = self.sudo().search([('expires_at', '<', now)], limit=batch)
            if not old:
                break
            by_company = {}
            for r in old:
                by_company.setdefault(r.company_id, 0)
                by_company[r.company_id] += 1
            for company, n in by_company.items():
                self.env['secure.guard.capture.audit'].record(
                    company, 'screenshots_purged', note=_('%s picture(s) past retention', n),
                    details={'count': n})
            old.unlink()
            if len(old) < batch:
                break
        return True
