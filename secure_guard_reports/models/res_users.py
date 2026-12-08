# -*- coding: utf-8 -*-
from odoo import fields, models


class ResUsers(models.Model):
    """Who a user may see, expressed as two computed sets that the record rules use.

    The sets are computed with sudo on purpose: the rule is evaluated with the *user's* rights,
    and an ordinary user may not be allowed to search employees. The sets contain ids only.
    """

    _inherit = 'res.users'

    sg_scope_department_ids = fields.Many2many(
        'hr.department', string='Departments this user leads (Secure Guard)',
        compute='_compute_sg_scope', compute_sudo=True)
    sg_scope_employee_ids = fields.Many2many(
        'hr.employee', string='Employee records of this user (Secure Guard)',
        compute='_compute_sg_scope', compute_sudo=True)

    def _compute_sg_scope(self):
        Department = self.env['hr.department'].sudo().with_context(active_test=False)
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        for user in self:
            own = Employee.search([('user_id', '=', user.id)])
            led = Department.search([('manager_id', 'in', own.ids)]) if own else Department
            # a manager also covers the departments below his or her own
            tree = Department.search([('id', 'child_of', led.ids)]) if led else Department
            user.sg_scope_employee_ids = own
            user.sg_scope_department_ids = tree
