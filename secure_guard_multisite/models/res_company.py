# -*- coding: utf-8 -*-
from odoo import api, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    def write(self, vals):
        res = super().write(vals)
        if vals.get('sg_tenant_slug'):
            for company in self:
                self.env['secure.guard.deployment']._provision_for_company(company)
        return res
