# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.connection_key import build_connection_key
from ..models.license_plan import LICENSE_TYPES


class SecureGuardLicenseGenerateWizard(models.TransientModel):
    """Generates one or more licences and shows their serials exactly once.

    The plaintext serial is stored only in this transient record, only until the user
    closes the dialog (or 15 minutes pass: see the purge cron), then it is gone for good.
    """

    _name = 'secure.guard.license.generate.wizard'
    _description = 'Generate Licence'

    state = fields.Selection([('form', 'Form'), ('done', 'Done')], default='form')
    company_id = fields.Many2one('res.company', string='Company', required=True,
                                 default=lambda self: self.env.company)
    plan_id = fields.Many2one('secure.guard.license.plan', string='Plan',
                              domain="['|', ('company_id', '=', False), "
                                     "('company_id', '=', company_id)]")
    label = fields.Char(string='Description')
    license_type = fields.Selection(LICENSE_TYPES, required=True, default='annual')
    duration_days = fields.Integer(required=True, default=365)
    max_devices = fields.Integer(string='Device limit', required=True, default=5)
    max_browser = fields.Integer(string='Browser limit', required=True, default=5)
    max_agent = fields.Integer(string='Agent limit', required=True, default=5)
    offline_grace_days = fields.Integer(required=True, default=7)
    activate_now = fields.Boolean(
        string='Start the term now', default=False,
        help='Off (default): the term starts at the first successful installation, so an '
             'unused key does not run down. On: the term starts today.')
    quantity = fields.Integer(default=1)
    serials_text = fields.Text(readonly=True)
    connection_keys_text = fields.Text(
        compute='_compute_connection_keys', string='Secure PC activation keys',
        help='Give each person this key. It carries the server, so no address is ever typed.')
    license_ids = fields.Many2many('secure.guard.license', string='Generated licences',
                                   readonly=True)

    @api.depends('serials_text', 'company_id')
    def _compute_connection_keys(self):
        # The deployment profile lives in secure_guard_multisite; absent -> serials only.
        deployment_model = self.env.get('secure.guard.deployment')
        for wiz in self:
            wiz.connection_keys_text = False
            if not (wiz.serials_text and deployment_model is not None):
                continue
            dep = deployment_model.sudo().search([('company_id', '=', wiz.company_id.id)], limit=1)
            if not (dep and dep.tenant_slug and dep.deployment_id and dep.base_url):
                continue
            wiz.connection_keys_text = '\n'.join(
                build_connection_key(dep._origin(), dep.api_path, dep.tenant_slug,
                                     dep.deployment_id, line.strip())
                for line in wiz.serials_text.splitlines() if line.strip())

    @api.onchange('plan_id')
    def _onchange_plan_id(self):
        if self.plan_id:
            for key, value in self.plan_id._license_defaults().items():
                self[key] = value

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Generate License')}

    def action_generate(self):
        self.ensure_one()
        if not self.plan_id:
            raise UserError(_('Choose a plan.'))
        if not 1 <= self.quantity <= 100:
            raise UserError(_('Quantity must be between 1 and 100.'))
        vals = {
            'company_id': self.company_id.id, 'plan_id': self.plan_id.id, 'label': self.label,
            'license_type': self.license_type, 'duration_days': self.duration_days,
            'max_devices': self.max_devices, 'max_browser': self.max_browser,
            'max_agent': self.max_agent, 'offline_grace_days': self.offline_grace_days,
        }
        try:
            issued = self.env['secure.guard.license'].generate([dict(vals)
                                                                for _i in range(self.quantity)])
        except Exception as exc:  # KeyConfigError -> readable message for the administrator
            if exc.__class__.__name__ == 'KeyConfigError':
                raise UserError(_('Server secret problem: %s. Ask your system administrator to '
                                  'set SG_LICENSE_HMAC_KEY.') % exc) from exc
            raise
        if self.activate_now:
            for lic, _serial in issued:
                lic.action_activate()
        self.write({
            'state': 'done', 'license_ids': [(6, 0, [lic.id for lic, _s in issued])],
            'serials_text': '\n'.join(serial for _l, serial in issued),
        })
        return self._reopen()

    def action_close(self):
        self.ensure_one()
        self.write({'serials_text': False})
        return {'type': 'ir.actions.act_window_close'}
