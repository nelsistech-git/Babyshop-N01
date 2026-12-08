# -*- coding: utf-8 -*-
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from . import crypto

EVENTS = [
    ('generated', 'Serial generated'),
    ('reissued', 'Serial re-issued'),
    ('activated', 'Licence activated'),
    ('device_activated', 'Device activated'),
    ('device_reactivated', 'Device re-activated'),
    ('device_deactivated', 'Device deactivated'),
    ('device_registered', 'Device details verified'),
    ('device_assigned', 'Device assigned'),
    ('renewed', 'Renewed'),
    ('suspended', 'Suspended'),
    ('resumed', 'Resumed'),
    ('revoked', 'Revoked'),
    ('expired', 'Expired'),
    ('lease_issued', 'Lease issued'),
    ('activation_denied', 'Activation denied'),
    ('fingerprint_mismatch', 'Fingerprint mismatch'),
    ('limit_reached', 'Limit reached'),
    ('plan_changed', 'Terms changed'),
]
ACTOR_TYPES = [('user', 'User'), ('device', 'Device'), ('api', 'Admin API'), ('system', 'System')]


class SecureGuardLicenseLog(models.Model):
    """Append-only, hash-chained history of everything that happens to a licence.

    * Rows can be created (through code only) but never edited or deleted through the ORM.
    * Each row stores ``row_hash = SHA-256(prev_hash | canonical row content)``, so a
      change made directly in the database breaks the chain and is detected by
      ``secure.guard.license.action_verify_log_chain``.
    """

    _name = 'secure.guard.license.log'
    _description = 'Secure Guard Licence Event Log'
    _order = 'id desc'

    license_id = fields.Many2one('secure.guard.license', required=True, ondelete='cascade',
                                 index=True, readonly=True)
    company_id = fields.Many2one('res.company', related='license_id.company_id', store=True,
                                 index=True)
    event = fields.Selection(EVENTS, required=True, readonly=True, index=True)
    at = fields.Datetime(string='Date', required=True, readonly=True, index=True)
    actor_type = fields.Selection(ACTOR_TYPES, required=True, readonly=True)
    actor_user_id = fields.Many2one('res.users', readonly=True, ondelete='set null')
    activation_id = fields.Many2one('secure.guard.license.activation', readonly=True,
                                    ondelete='set null')
    device_id = fields.Many2one('secure.guard.license.device', readonly=True,
                                ondelete='set null')
    ip = fields.Char(string='IP address', readonly=True)
    note = fields.Text(readonly=True)
    details = fields.Text(readonly=True, help='JSON with structured before/after values.')
    prev_hash = fields.Char(readonly=True)
    row_hash = fields.Char(readonly=True)

    # ------------------------------------------------------------------ immutability
    def write(self, vals):
        raise AccessError(_('Licence log entries are immutable.'))

    def unlink(self):
        # Rows disappear only through the DB-level cascade when a draft licence is removed.
        raise AccessError(_('Licence log entries cannot be deleted.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Licence log entries are written by the system only.'))
        return super().create(vals_list)

    # ------------------------------------------------------------------ chain
    @staticmethod
    def _row_material(license_id, event, at, actor_type, actor_user_id, activation_id, device_id,
                      ip, note, details):
        return crypto.canonical_json({
            'license': license_id, 'event': event, 'at': at, 'actor_type': actor_type,
            'actor_user': actor_user_id or 0, 'activation': activation_id or 0,
            'device': device_id or 0, 'ip': ip or '', 'note': note or '', 'details': details or '',
        })

    @api.model
    def record(self, license_, event, actor_type='system', actor_user=None, activation=None,
               device=None, ip=None, note=None, details=None):
        """Append one entry. Serialises per licence so the chain has no forks."""
        license_.ensure_one()
        self.env.cr.execute('SELECT id FROM secure_guard_license WHERE id = %s FOR UPDATE',
                            [license_.id])
        self.env.cr.execute(
            'SELECT row_hash FROM secure_guard_license_log WHERE license_id = %s '
            'ORDER BY id DESC LIMIT 1', [license_.id])
        row = self.env.cr.fetchone()
        prev = row[0] if row else ''
        at = fields.Datetime.to_string(fields.Datetime.now().replace(microsecond=0))
        details_json = json.dumps(details, sort_keys=True, separators=(',', ':'),
                                  default=str) if details else ''
        material = self._row_material(
            license_.id, event, at, actor_type, actor_user.id if actor_user else 0,
            activation.id if activation else 0, device.id if device else 0, ip, note,
            details_json)
        return self.sudo().create({
            'license_id': license_.id, 'event': event, 'at': at, 'actor_type': actor_type,
            'actor_user_id': actor_user.id if actor_user else False,
            'activation_id': activation.id if activation else False,
            'device_id': device.id if device else False,
            'ip': ip or False, 'note': note or False, 'details': details_json or False,
            'prev_hash': prev, 'row_hash': crypto.sha256_hex(prev + '|' + material),
        })

    def _verify_chain_for(self, license_):
        """-> (ok, first_bad_id). Recomputes every hash from the stored content."""
        rows = self.sudo().with_context(active_test=False).search(
            [('license_id', '=', license_.id)], order='id asc')
        prev = ''
        for row in rows:
            material = self._row_material(
                license_.id, row.event, fields.Datetime.to_string(row.at), row.actor_type,
                row.actor_user_id.id, row.activation_id.id, row.device_id.id, row.ip, row.note,
                row.details)
            if row.prev_hash != prev or row.row_hash != crypto.sha256_hex(prev + '|' + material):
                return False, row.id
            prev = row.row_hash
        return True, None
