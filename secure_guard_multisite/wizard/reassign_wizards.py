# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

OWNER = 'secure_guard_device.group_device_owner'
MIN_REASON = 5


def _reason(text):
    text = (text or '').strip()
    if len(text) < MIN_REASON:
        raise UserError(_('Please give a reason (at least %d characters). It is kept in the '
                          'reassignment history.', MIN_REASON))
    return text


class DeviceReassignWizard(models.TransientModel):
    """Change the office and/or employee of a computer, with a recorded reason.

    Stays inside the computer's own company: an office or employee of another company is refused
    (tenant isolation). Moving a computer to another COMPANY is not a reassignment - its agent is
    bound to its tenant's key - see doc/MULTI-OFFICE.md (revoke, then enrol again there)."""
    _name = 'secure.guard.device.reassign.wizard'
    _description = 'Reassign computer'

    device_id = fields.Many2one('secure.guard.device', required=True, readonly=True)
    company_id = fields.Many2one(related='device_id.company_id')
    office_id = fields.Many2one('secure.guard.office', domain="[('company_id', '=', company_id)]")
    employee_id = fields.Many2one('hr.employee', domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    reason = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        dev = self.device_id
        dev._require_level('manager')
        reason = _reason(self.reason)
        company = dev.company_id
        if self.office_id and self.office_id.company_id != company:
            raise ValidationError(_('That office belongs to another company.'))
        if self.employee_id and self.employee_id.company_id and self.employee_id.company_id != company:
            raise ValidationError(_('That employee belongs to another company.'))
        before = {'office': dev.office_id.id or None, 'employee': dev.employee_id.id or None}
        after = {'office': self.office_id.id or None, 'employee': self.employee_id.id or None}
        if before == after:
            raise UserError(_('Nothing to change.'))
        if before['office'] != after['office']:
            dev.write({'office_id': after['office'] or False})
        if before['employee'] != after['employee']:
            dev.write({'employee_id': after['employee'] or False})
        summary = _('%(d)s: office %(o1)s → %(o2)s, employee %(e1)s → %(e2)s', d=dev.name,
                    o1=dev.env['secure.guard.office'].browse(before['office']).name or '-',
                    o2=self.office_id.name or '-',
                    e1=dev.env['hr.employee'].sudo().browse(before['employee']).name or '-',
                    e2=self.employee_id.sudo().name or '-')
        self.env['secure.guard.reassignment']._record(
            'device', company, reason, summary, {'before': before, 'after': after},
            license_device=dev.license_device_id, device=dev)
        dev.message_post(body=_('Reassigned. Reason: %s', reason))
        return {'type': 'ir.actions.act_window_close'}


class LicenseReassignWizard(models.TransientModel):
    """Move a licensed device (and its browser/agent installations) to another licence of the
    SAME company. Checks the target's state and limits first; the installations keep working and
    receive a lease from the new licence on their next refresh (their lease version only grows)."""
    _name = 'secure.guard.license.reassign.wizard'
    _description = 'Move device to another licence'

    license_device_id = fields.Many2one('secure.guard.license.device', required=True, readonly=True)
    company_id = fields.Many2one(related='license_device_id.company_id')
    from_license_id = fields.Many2one(related='license_device_id.license_id', string='Current licence')
    to_license_id = fields.Many2one('secure.guard.license', string='New licence', required=True,
                                    domain="[('company_id', '=', company_id), ('state', '=', 'active'), ('id', '!=', from_license_id)]")
    reason = fields.Text(required=True)

    def _check_target(self):
        ld, target = self.license_device_id.sudo(), self.to_license_id.sudo()
        if target.company_id != ld.company_id:
            raise ValidationError(_('A device can only move between licences of the same company.'))
        if target.state != 'active':
            raise UserError(_('The new licence is %s, not active.', target.state))
        if target == ld.license_id:
            raise UserError(_('The device already uses this licence.'))
        Dev, Act = self.env['secure.guard.license.device'].sudo(), self.env['secure.guard.license.activation'].sudo()
        if Dev.search_count([('license_id', '=', target.id), ('state', '=', 'active')]) >= target.max_devices \
                and ld.state == 'active':
            raise UserError(_('The new licence has no free device slot (limit %d).', target.max_devices))
        if Dev.search_count([('license_id', '=', target.id), ('fingerprint_hash', '=', ld.fingerprint_hash)]):
            raise UserError(_('The new licence already holds this computer.'))
        for act in ld.activation_ids.filtered(lambda a: a.state == 'active'):
            limit = target['max_' + act.product]
            used = Act.search_count([('license_id', '=', target.id), ('product', '=', act.product),
                                     ('state', '=', 'active')])
            if used >= limit:
                raise UserError(_('The new licence has no free %(p)s installation (limit %(n)d).',
                                  p=act.product, n=limit))

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group(OWNER):
            raise AccessError(_('Only device owners can move a device to another licence.'))
        reason = _reason(self.reason)
        self._check_target()
        ld, target = self.license_device_id.sudo(), self.to_license_id.sudo()
        old = ld.license_id
        acts = ld.activation_ids
        ld.write({'license_id': target.id})
        acts.write({'license_id': target.id})
        Log = self.env['secure.guard.license.log']
        details = {'from': old.id, 'to': target.id, 'device': ld.id}
        Log.record(old, 'device_assigned', actor_type='user', actor_user=self.env.user, device=ld,
                   note=_('Moved to %s: %s', target.display_name, reason), details=details)
        Log.record(target, 'device_assigned', actor_type='user', actor_user=self.env.user, device=ld,
                   note=_('Moved from %s: %s', old.display_name, reason), details=details)
        dev = self.env['secure.guard.device'].sudo().search([('license_device_id', '=', ld.id)], limit=1)
        self.env['secure.guard.reassignment']._record(
            'license', ld.company_id, reason,
            _('%(d)s: %(a)s → %(b)s', d=ld.name, a=old.display_name, b=target.display_name),
            details, license_device=ld, device=dev)
        return {'type': 'ir.actions.act_window_close'}
