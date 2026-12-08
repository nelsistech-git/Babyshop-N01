# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError

PRODUCTS = [('browser', 'Browser'), ('agent', 'Agent')]


class SecureGuardLicenseActivation(models.Model):
    """One installation of one product on one device.

    Rows are never deleted: re-installing closes the old row and opens a new one, so the
    full activation history of a licence is always available.
    ``install_id`` is the public identifier returned to the client as ``device_id``;
    ``public_key`` is the installation's own Ed25519 key used for challenge-response.
    """

    _name = 'secure.guard.license.activation'
    _description = 'Secure Guard Licence Activation'
    _order = 'activated_at desc, id desc'

    name = fields.Char(compute='_compute_name')
    install_id = fields.Char(required=True, copy=False, readonly=True, index=True)
    license_id = fields.Many2one('secure.guard.license', required=True, index=True,
                                 ondelete='restrict', readonly=True)
    device_id = fields.Many2one('secure.guard.license.device', required=True, index=True,
                                ondelete='restrict', readonly=True)
    company_id = fields.Many2one('res.company', related='license_id.company_id', store=True,
                                 index=True)
    product = fields.Selection(PRODUCTS, required=True, readonly=True)
    state = fields.Selection(
        [('active', 'Active'), ('deactivated', 'Deactivated'), ('revoked', 'Revoked')],
        required=True, default='active', index=True, readonly=True)
    public_key = fields.Text(readonly=True, copy=False, groups='base.group_system')
    app_version = fields.Char(readonly=True)
    activated_at = fields.Datetime(readonly=True)
    last_validated_at = fields.Datetime(readonly=True)
    deactivated_at = fields.Datetime(readonly=True)
    end_reason = fields.Char(readonly=True)
    public_ip = fields.Char(string='Last public IP', readonly=True)
    lease_version = fields.Integer(readonly=True, default=0, copy=False)
    # Single outstanding challenge per installation (stored hashed, consumed atomically).
    auth_nonce_hash = fields.Char(readonly=True, copy=False, groups='base.group_system')
    auth_nonce_expires = fields.Datetime(readonly=True, copy=False, groups='base.group_system')

    _sql_constraints = [
        ('install_id_uniq', 'unique(install_id)', 'Duplicate installation identifier.'),
    ]

    def init(self):
        # At most one *active* activation per device+product, enforced by the database.
        self.env.cr.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS secure_guard_license_activation_one_active '
            "ON secure_guard_license_activation (device_id, product) WHERE state = 'active'")

    @api.depends('product', 'device_id.name')
    def _compute_name(self):
        for act in self:
            act.name = '%s @ %s' % (dict(PRODUCTS).get(act.product, ''), act.device_id.name or '?')

    # ------------------------------------------------------------------ transitions
    def _end(self, state, reason, actor_type='user', actor_user=None, ip=None, event=None):
        """Close activations (idempotent for already-closed rows)."""
        for act in self.filtered(lambda a: a.state == 'active'):
            act.sudo().write({'state': state, 'deactivated_at': fields.Datetime.now(),
                       'end_reason': reason,
                       'auth_nonce_hash': False, 'auth_nonce_expires': False})
            self.env['secure.guard.license.log'].record(
                act.license_id, event or ('device_deactivated' if state == 'deactivated'
                                          else 'revoked'),
                actor_type=actor_type, actor_user=actor_user, activation=act, device=act.device_id,
                ip=ip, note=reason)

    def write(self, vals):
        if not self.env.su:
            raise AccessError(_('Activations change only through licence actions.'))
        return super().write(vals)

    def action_deactivate(self):
        """Manager frees the seat (e.g. a PC was retired)."""
        self._check_manager()
        self._end('deactivated', _('Deactivated by administrator'), actor_type='user',
                  actor_user=self.env.user)
        return True

    def action_revoke(self):
        self._check_manager()
        self._end('revoked', _('Revoked by administrator'), actor_type='user',
                  actor_user=self.env.user)
        return True

    def _check_manager(self):
        if self.env.su:
            return
        if not self.env.user.has_group('secure_guard_license.group_license_manager'):
            raise AccessError(_('Only licence managers can do this.'))
        if self:
            self.check_access_rule('write')       # actions write through sudo(): enforce the tenant rule first
