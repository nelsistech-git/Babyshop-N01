# -*- coding: utf-8 -*-
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import multisite_logic as logic

HOST_RE = re.compile(r'^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$')


class SecureGuardVpnGateway(models.Model):
    """A company-operated VPN gateway that gives an office a STATIC egress address.

    This record DESCRIBES the company's own approved infrastructure so the server can verify that
    traffic really leaves through it. It stores no keys, passwords or configuration files, and the
    product never creates tunnels, changes routes or alters the address a server sees.
    """
    _name = 'secure.guard.vpn.gateway'
    _description = 'Secure Guard VPN Gateway (approved, company-operated)'
    _inherit = ['mail.thread']
    _order = 'company_id, name'

    name = fields.Char(required=True, tracking=True)
    company_id = fields.Many2one('res.company', required=True, index=True, tracking=True,
                                 default=lambda self: self.env.company, ondelete='restrict')
    kind = fields.Selection([('wireguard', 'WireGuard'), ('ipsec', 'IPsec / IKEv2'),
                             ('openvpn', 'OpenVPN'), ('other', 'Other')], default='wireguard',
                            required=True, help='Informational only.')
    endpoint_host = fields.Char(string='Gateway host name', tracking=True,
                                help='Host name only (no scheme, no credentials).')
    egress_ranges = fields.Text(
        string='Static egress addresses', tracking=True,
        help='The PUBLIC addresses this gateway uses towards the internet, one per line '
             '(203.0.113.10 or 203.0.113.0/28). The server compares the address it observes with '
             'these. Private ranges and very broad ranges are refused.')
    state = fields.Selection([('draft', 'Draft'), ('active', 'Active'), ('disabled', 'Disabled')],
                             default='draft', required=True, tracking=True)
    office_ids = fields.Many2many('secure.guard.office', 'sg_vpn_gateway_office_rel',
                                  'gateway_id', 'office_id', string='Offices using this gateway',
                                  domain="[('company_id', '=', company_id)]")
    recent_match = fields.Integer(compute='_compute_recent', string='Matching (24 h)')
    recent_mismatch = fields.Integer(compute='_compute_recent', string='Not matching (24 h)')
    note = fields.Text()

    _sql_constraints = [('name_company_uniq', 'unique(company_id, name)',
                         'A gateway with this name already exists in the company.')]

    @api.constrains('egress_ranges', 'endpoint_host', 'office_ids', 'state')
    def _check_values(self):
        for rec in self:
            if rec.egress_ranges:
                _nets, err = logic.validate_egress_ranges(rec.egress_ranges)
                if err:
                    raise ValidationError(err)
            if rec.endpoint_host and not HOST_RE.match(rec.endpoint_host.strip()):
                raise ValidationError(_('The gateway host name is not valid (host name only).'))
            if any(o.company_id != rec.company_id for o in rec.office_ids):
                raise ValidationError(_('Offices must belong to the same company as the gateway.'))
            if rec.state == 'active' and not rec.egress_ranges:
                raise ValidationError(_('An active gateway needs at least one static egress address.'))

    def _compute_recent(self):
        Conn = self.env['secure.guard.connection']
        since = fields.Datetime.subtract(fields.Datetime.now(), hours=24)
        for rec in self:
            base = [('vpn_gateway_id', '=', rec.id), ('last_seen_at', '>=', since)]
            rec.recent_match = Conn.search_count(base + [('egress', '=', 'match')])
            rec.recent_mismatch = Conn.search_count(base + [('egress', '=', 'mismatch')])

    def action_activate(self):
        self.write({'state': 'active'})

    def action_disable(self):
        self.write({'state': 'disabled'})
