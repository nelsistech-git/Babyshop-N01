# -*- coding: utf-8 -*-
import base64
import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import device_logic

# Installer containers: Windows Installer database (OLE compound file) and macOS flat package (xar).
MAGIC = {'windows': (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', ('.msi',)),
         'macos': (b'xar!', ('.pkg',))}
MAX_PACKAGE_BYTES = 200 * 1024 * 1024
OWNER_GROUP = 'secure_guard_device.group_device_owner'
LOCKED_AFTER_PUBLISH = {'platform', 'channel', 'version', 'package', 'package_name'}


class SecureGuardAgentRelease(models.Model):
    """An agent installer offered to a tenant's computers for automatic update.

    The server computes the SHA-256 itself and signs the release metadata with the tenant key;
    the agent additionally verifies the operating-system code signature of the package against
    the publisher identity it was installed with. A published release is immutable.
    """

    _name = 'secure.guard.agent.release'
    _description = 'Secure Guard Agent Release'
    _inherit = ['mail.thread']
    _order = 'platform, channel, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict',
                                 default=lambda self: self.env.company)
    platform = fields.Selection([('windows', 'Windows (.msi)'), ('macos', 'macOS (.pkg)')],
                                required=True, tracking=True)
    channel = fields.Selection([('stable', 'Stable'), ('beta', 'Beta')], default='stable',
                               required=True, tracking=True)
    version = fields.Char(required=True, tracking=True, help='major.minor.patch, e.g. 1.2.0')
    min_version = fields.Char(string='Minimum supported version',
                              help='Agents older than this must update (the update is marked '
                                   'mandatory).')
    mandatory = fields.Boolean(help='Mark the update mandatory for every agent.')
    package = fields.Binary(attachment=True, groups=OWNER_GROUP, copy=False)
    package_name = fields.Char(copy=False)
    sha256 = fields.Char(string='SHA-256', readonly=True, copy=False)
    size = fields.Integer(readonly=True, copy=False)
    notes = fields.Text(string='Release notes')
    state = fields.Selection([('draft', 'Draft'), ('published', 'Published'),
                              ('withdrawn', 'Withdrawn')], default='draft', readonly=True,
                             tracking=True)
    published_by = fields.Many2one('res.users', readonly=True)
    published_on = fields.Datetime(readonly=True)

    _sql_constraints = [
        ('release_uniq', 'unique(company_id, platform, channel, version)',
         'This version already exists for this platform and channel.'),
    ]

    @api.depends('platform', 'version')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s %s' % (dict(self._fields['platform'].selection).get(
                rec.platform, '').split(' ')[0], rec.version or '')

    @api.constrains('version', 'min_version')
    def _check_versions(self):
        for rec in self:
            for value in (rec.version, rec.min_version):
                if value and not device_logic.VERSION_RE.match(value):
                    raise ValidationError(_('"%s" is not a version. Use major.minor.patch, e.g. 1.2.0.',
                                            value))

    # ------------------------------------------------------------------ package handling
    def _check_package(self, vals, platform):
        if platform not in MAGIC:
            raise ValidationError(_('Choose the platform before uploading the package.'))
        raw = base64.b64decode(vals['package'])
        magic, exts = MAGIC[platform]
        name = (vals.get('package_name') or '').lower()
        if not raw or len(raw) > MAX_PACKAGE_BYTES:
            raise ValidationError(_('The package is empty or larger than 200 MB.'))
        if not raw.startswith(magic) or (name and not name.endswith(exts)):
            raise ValidationError(_('This does not look like a %s installer.', exts[0]))
        vals['sha256'] = hashlib.sha256(raw).hexdigest()
        vals['size'] = len(raw)

    @api.model_create_multi
    def create(self, vals_list):
        self._require_owner()
        for vals in vals_list:
            if vals.get('package'):
                self._check_package(vals, vals.get('platform'))
        return super().create(vals_list)

    def write(self, vals):
        self._require_owner()
        for rec in self:
            if rec.state != 'draft' and LOCKED_AFTER_PUBLISH & set(vals):
                raise UserError(_('A published release cannot be changed. Withdraw it and '
                                  'create a new version.'))
        if vals.get('package'):
            for rec in self:
                self._check_package(vals, vals.get('platform') or rec.platform)
        return super().write(vals)

    def _require_owner(self):
        if not (self.env.su or self.env.user.has_group(OWNER_GROUP)):
            raise AccessError(_('Only device owners can manage agent releases.'))

    # ------------------------------------------------------------------ lifecycle
    def action_publish(self):
        self._require_owner()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only a draft can be published.'))
            if not rec.sha256 or not rec.sudo().package:
                raise UserError(_('Upload the installer package first.'))
            rec.write({'state': 'published', 'published_by': self.env.user.id,
                       'published_on': fields.Datetime.now()})
            rec.message_post(body=_('Published. SHA-256 %s', rec.sha256))
        return True

    def action_withdraw(self):
        self._require_owner()
        for rec in self:
            if rec.state != 'published':
                raise UserError(_('Only a published release can be withdrawn.'))
            rec.write({'state': 'withdrawn'})
            rec.message_post(body=_('Withdrawn: no longer offered to computers.'))
        return True

    def unlink(self):
        self._require_owner()
        if any(r.state == 'published' for r in self):
            raise UserError(_('A published release cannot be deleted. Withdraw it instead.'))
        return super().unlink()

    @api.model
    def _published_for(self, company):
        """Plain dicts for ``device_logic.select_release``."""
        rows = self.sudo().search([('company_id', '=', company.id), ('state', '=', 'published')])
        return [{'id': r.id, 'platform': r.platform, 'channel': r.channel, 'version': r.version,
                 'state': r.state, 'sha256': r.sha256, 'size': r.size,
                 'min_version': r.min_version, 'mandatory': r.mandatory} for r in rows]
