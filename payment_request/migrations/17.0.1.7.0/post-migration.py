# -*- coding: utf-8 -*-
"""Link every own bank account to its bank journal (the credited bank now follows the line's Debit A/C)."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for company in env['res.company'].search([]):
        company.action_pr_link_bank_journals()
