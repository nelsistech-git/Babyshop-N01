# -*- coding: utf-8 -*-
import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import crypto

_logger = logging.getLogger(__name__)

SLUG_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$')


class ResCompany(models.Model):
    """A company is a Secure Guard tenant. It owns the licence signing key pair."""

    _inherit = 'res.company'

    sg_tenant_slug = fields.Char(
        string='Tenant ID', copy=False, index=True,
        help='Lower-case identifier sent by the browser/agent in the X-SG-Tenant header.')
    sg_signing_key_id = fields.Char(string='Signing Key ID', readonly=True, copy=False)
    sg_signing_public_key = fields.Text(string='Signing Public Key (Ed25519, SPKI base64)',
                                        readonly=True, copy=False)
    # Encrypted with AES-256-GCM under SG_FIELD_ENCRYPTION_KEY. Not readable through the
    # ORM by anyone but the Settings group, and never shown in any view.
    sg_signing_private_key_enc = fields.Text(readonly=True, copy=False, prefetch=False,
                                             groups='base.group_system')

    _sql_constraints = [
        ('sg_tenant_slug_uniq', 'unique(sg_tenant_slug)', 'This Tenant ID is already in use.'),
    ]

    @api.constrains('sg_tenant_slug')
    def _check_sg_tenant_slug(self):
        for company in self:
            slug = company.sg_tenant_slug
            if not slug:
                continue
            if not SLUG_RE.match(slug):
                raise ValidationError(_(
                    'Tenant ID must be 3-64 characters: lower-case letters, digits and hyphens, '
                    'starting and ending with a letter or digit.'))

    def write(self, vals):
        # Installed clients pin the tenant slug; renaming it would orphan them.
        if 'sg_tenant_slug' in vals:
            for company in self:
                if company.sg_tenant_slug and company.sg_tenant_slug != vals['sg_tenant_slug'] \
                        and self.env['secure.guard.license'].sudo().with_context(
                            active_test=False).search_count([('company_id', '=', company.id)]):
                    raise UserError(_(
                        'The Tenant ID cannot be changed once licences exist: installed '
                        'software has the old value pinned.'))
        return super().write(vals)

    # ------------------------------------------------------------------ signing keys
    def _sg_encryption_key(self):
        return crypto.derive_key(crypto.load_secret('SG_FIELD_ENCRYPTION_KEY'), 'field-encryption')

    def _sg_aad(self):
        self.ensure_one()
        return ('sg-signing-key:%d' % self.id).encode()

    def _sg_ensure_signing_key(self):
        """Create this tenant's Ed25519 key pair once. Never rotates silently: installed
        clients pin the public key at activation, so a new key would orphan them."""
        self.ensure_one()
        company = self.sudo()
        if company.sg_signing_private_key_enc:
            return company
        # Serialise concurrent first-time generation.
        self.env.cr.execute('SELECT id FROM res_company WHERE id = %s FOR UPDATE', [self.id])
        company.invalidate_recordset(['sg_signing_private_key_enc'])
        if company.sg_signing_private_key_enc:
            return company
        private_der, public_b64 = crypto.generate_keypair()
        company.write({
            'sg_signing_private_key_enc': crypto.seal(self._sg_encryption_key(), private_der,
                                                     self._sg_aad()),
            'sg_signing_public_key': public_b64,
            'sg_signing_key_id': crypto.key_id_for(public_b64),
        })
        _logger.info('Secure Guard: signing key %s created for company %s',
                     company.sg_signing_key_id, company.id)
        return company

    def _sg_signing_private_der(self):
        self.ensure_one()
        company = self._sg_ensure_signing_key()
        return crypto.unseal(self._sg_encryption_key(), company.sg_signing_private_key_enc,
                             self._sg_aad())

    def action_sg_generate_signing_key(self):
        if not (self.env.su or self.env.user.has_group(
                'secure_guard_license.group_license_manager')):
            raise AccessError(_('Only licence managers can do this.'))
        for company in self:
            if not company.sg_tenant_slug:
                raise UserError(_('Set a Tenant ID first.'))
            try:
                company._sg_ensure_signing_key()
            except crypto.KeyConfigError as exc:
                raise UserError(_('Server secret problem: %s') % exc) from exc
        return True
