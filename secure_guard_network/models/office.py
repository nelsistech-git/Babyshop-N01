# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import office_logic


class SecureGuardOffice(models.Model):
    """A physical location (office, factory, warehouse) that devices are assigned to.

    ``public_ip_ranges`` lists the *public* addresses the location connects from, one range per
    line (``203.0.113.0/24`` or a single address). They are only used to suggest an office for
    a device from the public IP the server saw; the owner decides.
    """

    _name = 'secure.guard.office'
    _description = 'Secure Guard Office'
    _inherit = ['mail.thread']
    _order = 'company_id, name'

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(string='Short code', tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, index=True, tracking=True,
                                 default=lambda self: self.env.company, ondelete='restrict')
    city = fields.Char()
    country_id = fields.Many2one('res.country')
    public_ip_ranges = fields.Text(
        string='Public address ranges', tracking=True,
        help='One range per line, e.g. 203.0.113.0/24 or 198.51.100.7. Private (RFC 1918) '
             'addresses are not accepted here: the server only ever sees the public address.')
    note = fields.Text()

    _sql_constraints = [
        ('name_company_uniq', 'unique(company_id, name)',
         'An office with this name already exists in the company.'),
    ]

    @api.constrains('public_ip_ranges')
    def _check_ranges(self):
        for rec in self:
            nets, bad = office_logic.parse_cidrs(rec.public_ip_ranges)
            if bad:
                raise ValidationError(_('Not a valid address range: %s', ', '.join(bad[:5])))
            for net in nets:
                if any(net.version == p.version and net.subnet_of(p)
                       for p in office_logic._NON_PUBLIC):
                    raise ValidationError(_(
                        'Private address ranges cannot be used here (%s). The server only sees '
                        'the office\'s public address.', net))

    @api.model
    def suggest_for_ip(self, company, ip):
        """Office of ``company`` whose ranges contain ``ip`` (longest prefix), else empty."""
        offices = self.sudo().search([('company_id', '=', company.id)])
        office_id = office_logic.match_office(
            ip, [(o.id, o.public_ip_ranges or '') for o in offices])
        return self.sudo().browse(office_id) if office_id else self.sudo().browse()
