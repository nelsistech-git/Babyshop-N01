# -*- coding: utf-8 -*-
import json

from odoo import api, fields, models


class ClientConfigWizard(models.TransientModel):
    """Shows what installers must be given so an installation is bound to THIS deployment.
    Contains no secrets: tenant id, server address and the (public) deployment id only.
    Licence serials are never part of it."""
    _name = 'secure.guard.client.config.wizard'
    _description = 'Client configuration export'

    deployment_id = fields.Many2one('secure.guard.deployment', required=True, readonly=True)
    browser_json = fields.Text(compute='_compute_texts')
    agent_json = fields.Text(compute='_compute_texts')
    windows_command = fields.Text(compute='_compute_texts')
    macos_command = fields.Text(compute='_compute_texts')

    @api.depends('deployment_id')
    def _compute_texts(self):
        for wiz in self:
            cfg = wiz.deployment_id.client_config()
            b, a = cfg['browser'], cfg['agent']
            wiz.browser_json = json.dumps(b, indent=2)
            wiz.agent_json = json.dumps(a, indent=2)
            wiz.windows_command = (
                'msiexec /i SecureAgent.msi /qn SERVERURL="%s" TENANT="%s" DEPLOYMENT="%s"'
                % (a['odoo_base_url'], a['tenant_slug'], a['deployment_id']))
            wiz.macos_command = (
                'sudo secure-agent-daemon configure --server %s --tenant %s --deployment %s'
                % (a['odoo_base_url'], a['tenant_slug'], a['deployment_id']))
