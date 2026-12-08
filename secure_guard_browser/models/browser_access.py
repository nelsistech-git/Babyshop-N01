# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class SecureGuardBrowserAccess(models.Model):
    """Permission for one browser user to sign in from one licensed device.

    Removing a grant ends that user's sessions on that device immediately.
    """

    _name = 'secure.guard.browser.access'
    _description = 'Secure Guard Browser User Device Access'
    _order = 'user_id, device_id'

    user_id = fields.Many2one('secure.guard.browser.user', string='Browser user', required=True,
                              index=True, ondelete='cascade')
    device_id = fields.Many2one('secure.guard.license.device', string='Device', required=True,
                                index=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='user_id.company_id', store=True,
                                 index=True)
    employee_id = fields.Many2one('hr.employee', related='user_id.employee_id', store=True)
    user_state = fields.Selection(related='user_id.state', string='User status')
    device_state = fields.Selection(related='device_id.state', string='Device status')
    device_employee_id = fields.Many2one('hr.employee', related='device_id.employee_id',
                                         string='Device assigned to')
    granted_by = fields.Many2one('res.users', readonly=True, ondelete='set null')
    granted_on = fields.Datetime(readonly=True)
    note = fields.Char()

    _sql_constraints = [
        ('user_device_uniq', 'unique(user_id, device_id)',
         'This user already has access to this device.'),
    ]

    @api.constrains('user_id', 'device_id')
    def _check_same_company(self):
        for rec in self:
            if rec.device_id.sudo().company_id != rec.user_id.company_id:
                raise ValidationError(_('The device and the browser user belong to different '
                                        'companies.'))

    def _check_manager(self):
        if not (self.env.su or self.env.user.has_group(
                'secure_guard_browser.group_browser_manager')):
            raise AccessError(_('Only browser-user managers can change device access.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_manager()
        for vals in vals_list:
            vals.setdefault('granted_by', self.env.user.id)
            vals.setdefault('granted_on', fields.Datetime.now())
        records = super().create(vals_list)
        for rec in records:
            self.env['secure.guard.browser.login.log'].record(
                rec.company_id, 'device_granted', user=rec.user_id, device=rec.device_id.sudo(),
                actor=self.env.user)
            rec.user_id.message_post(body=_('Device access granted: %s',
                                            rec.device_id.sudo().name))
        return records

    def write(self, vals):
        self._check_manager()
        if {'user_id', 'device_id'} & set(vals):
            raise AccessError(_('Remove the access and add a new one instead of changing it.'))
        return super().write(vals)

    def unlink(self):
        self._check_manager()
        Log = self.env['secure.guard.browser.login.log']
        for rec in self:
            device = rec.device_id.sudo()
            if rec.user_id.device_policy == 'assigned':
                # Without the grant the user may no longer use the device: end live sessions now.
                rec.user_id.sudo().session_ids.filtered(
                    lambda s, d=device: s.state == 'active' and s.device_id == d)._end(
                        'revoked', 'Device access removed', actor_user=self.env.user)
            Log.record(rec.company_id, 'device_removed', user=rec.user_id, device=device,
                       actor=self.env.user)
            rec.user_id.message_post(body=_('Device access removed: %s', device.name))
        return super().unlink()
