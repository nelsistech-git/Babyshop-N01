# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class SecureGuardLicenseDevice(models.Model):
    """A physical computer known to one licence.

    One device can hold several activations (e.g. Browser *and* Agent on the same PC)
    but occupies a single seat of the licence's device limit.
    Identity = (licence, keyed hash of the client-supplied machine fingerprint).
    """

    _name = 'secure.guard.license.device'
    _description = 'Secure Guard Licensed Device'
    _inherit = ['mail.thread']
    _order = 'last_seen desc, id desc'

    name = fields.Char(string='Device name', required=True, tracking=True)
    license_id = fields.Many2one('secure.guard.license', required=True, index=True,
                                 ondelete='restrict', readonly=True)
    company_id = fields.Many2one('res.company', related='license_id.company_id', store=True,
                                 index=True)
    fingerprint_hash = fields.Char(required=True, readonly=True, copy=False, index=True,
                                   groups='base.group_system')
    fingerprint_short = fields.Char(string='Fingerprint ID', compute='_compute_fingerprint_short')
    os = fields.Char(string='Operating system', readonly=True)
    os_version = fields.Char(readonly=True)
    first_seen = fields.Datetime(readonly=True)
    last_seen = fields.Datetime(readonly=True)
    last_public_ip = fields.Char(string='Last public IP', readonly=True)
    activation_ids = fields.One2many('secure.guard.license.activation', 'device_id',
                                     readonly=True)
    state = fields.Selection(
        [('active', 'Active'), ('inactive', 'Inactive'), ('revoked', 'Revoked')],
        compute='_compute_state', store=True, index=True)
    active_products = fields.Char(compute='_compute_state', store=True)
    # Device assignment ------------------------------------------------------------
    employee_id = fields.Many2one('hr.employee', string='Assigned employee', tracking=True,
                                  index=True, ondelete='set null')
    assigned_on = fields.Datetime(readonly=True)
    assigned_by = fields.Many2one('res.users', readonly=True)
    location_note = fields.Char(string='Office / location', tracking=True)
    note = fields.Text()

    _sql_constraints = [
        ('license_fingerprint_uniq', 'unique(license_id, fingerprint_hash)',
         'This device is already registered on the licence.'),
    ]

    @api.depends('fingerprint_hash')
    def _compute_fingerprint_short(self):
        for dev in self:
            dev.fingerprint_short = (dev.sudo().fingerprint_hash or '')[:12]

    @api.depends('activation_ids.state', 'activation_ids.product')
    def _compute_state(self):
        for dev in self:
            active = dev.activation_ids.filtered(lambda a: a.state == 'active')
            if active:
                dev.state = 'active'
            elif dev.activation_ids and all(a.state == 'revoked' for a in dev.activation_ids):
                dev.state = 'revoked'
            else:
                dev.state = 'inactive'
            dev.active_products = ', '.join(sorted(set(active.mapped('product')))) or False

    # ------------------------------------------------------------------ assignment
    def write(self, vals):
        if 'employee_id' in vals:
            if not (self.env.su or self.env.user.has_group(
                    'secure_guard_license.group_license_manager')):
                raise AccessError(_('Only licence managers can assign devices.'))
            vals = dict(vals, assigned_on=fields.Datetime.now(), assigned_by=self.env.user.id)
            for dev in self:
                if dev.employee_id.id != vals['employee_id']:
                    self.env['secure.guard.license.log'].record(
                        dev.license_id, 'device_assigned',
                        actor_type='user', actor_user=self.env.user, device=dev,
                        note=_('Assigned to %s') % (
                            self.env['hr.employee'].browse(vals['employee_id']).sudo().name
                            or _('nobody')),
                        details={'from': dev.employee_id.id or None,
                                 'to': vals['employee_id'] or None})
        return super().write(vals)
