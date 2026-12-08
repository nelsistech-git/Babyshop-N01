# -*- coding: utf-8 -*-
from odoo import api, fields, models


class SecureGuardOffice(models.Model):
    _inherit = 'secure.guard.office'

    egress_policy = fields.Selection(
        [('none', 'No expectation'), ('expected', 'Expect traffic through a company gateway')],
        default='none', required=True, tracking=True,
        help='With "expect", each connection of a device of this office is compared with the '
             'static egress addresses of the office\'s active gateways. A difference is recorded '
             'and flagged. Nothing is blocked.')
    vpn_gateway_ids = fields.Many2many('secure.guard.vpn.gateway', 'sg_vpn_gateway_office_rel',
                                       'office_id', 'gateway_id', string='VPN gateways')
    device_count = fields.Integer(compute='_compute_device_count')
    connection_count = fields.Integer(compute='_compute_device_count')

    def _compute_device_count(self):
        Dev, Conn = self.env['secure.guard.device'], self.env['secure.guard.connection']
        for rec in self:
            rec.device_count = Dev.search_count([('office_id', '=', rec.id)])
            rec.connection_count = Conn.search_count([('office_id', '=', rec.id)])

    def _egress_ranges_text(self):
        self.ensure_one()
        gws = self.sudo().vpn_gateway_ids.filtered(lambda g: g.state == 'active')
        return '\n'.join(g.egress_ranges for g in gws if g.egress_ranges)

    def action_open_devices(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.name, 'res_model': 'secure.guard.device',
                'view_mode': 'tree,form', 'domain': [('office_id', '=', self.id)]}

    def action_open_connections(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.name,
                'res_model': 'secure.guard.connection', 'view_mode': 'tree,form',
                'domain': [('office_id', '=', self.id)]}
