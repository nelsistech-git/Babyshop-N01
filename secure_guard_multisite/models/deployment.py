# -*- coding: utf-8 -*-
import json
import logging
import time
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import config as odoo_config

from . import multisite_logic as logic

_logger = logging.getLogger(__name__)
API_PATH_RE = r'^/[A-Za-z0-9/_-]*$'


class SecureGuardDeployment(models.Model):
    """The identity of THIS Odoo deployment for one company (tenant).

    One row per company. Installed browsers and agents bind to ``deployment_id`` (a random UUID
    generated once, never editable) and to the origin in ``base_url``. Moving the server to a new
    address is a two-step, owner-authorised operation: first list the new address under
    *Authorised successor addresses* (installed software learns it from the signed identity), then
    switch ``base_url``. An address nobody announced is never followed.
    """
    _name = 'secure.guard.deployment'
    _description = 'Secure Guard Server Deployment'
    _inherit = ['mail.thread']
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict',
                                 default=lambda self: self.env.company, tracking=True)
    tenant_slug = fields.Char(related='company_id.sg_tenant_slug', string='Tenant ID')
    deployment_id = fields.Char(readonly=True, copy=False, index=True,
                                default=lambda self: str(uuid.uuid4()),
                                help='Random, permanent identifier of this company deployment.')
    base_url = fields.Char(string='Server address', required=True, tracking=True,
                           help='The public https:// address installed software uses, e.g. '
                                'https://erp.companydomain.com (site root only).')
    api_path = fields.Char(default='/sg/api/v1', required=True)
    successor_origins = fields.Text(
        string='Authorised successor addresses', tracking=True,
        help='One address per line. Announce a new address here BEFORE moving the server, so '
             'installed software accepts the move. Never list an address you do not control.')
    last_check_at = fields.Datetime(readonly=True)
    last_check_status = fields.Selection(
        [('ok', 'Healthy'), ('info', 'Notes'), ('warn', 'Warnings'), ('fail', 'Problems')],
        readonly=True)
    last_check_json = fields.Text(readonly=True)
    check_html = fields.Html(compute='_compute_check_html', sanitize=True)
    device_count = fields.Integer(compute='_compute_counts')
    office_count = fields.Integer(compute='_compute_counts')
    note = fields.Text()

    _sql_constraints = [
        ('company_uniq', 'unique(company_id)', 'This company already has a deployment profile.'),
        ('deployment_uniq', 'unique(deployment_id)', 'Duplicate deployment ID.'),
    ]

    # ------------------------------------------------------------------ helpers
    def _allow_http(self):
        return self.env['ir.config_parameter'].sudo().get_param(
            'secure_guard_multisite.allow_loopback_http') == '1'

    def _norm(self, url):
        try:
            return logic.normalize_origin(url, self._allow_http())
        except ValueError as exc:
            raise ValidationError(str(exc)) from None

    def _origin(self):
        self.ensure_one()
        return self._norm(self.base_url)

    def _successors(self):
        self.ensure_one()
        origins, _bad = logic.parse_origins(self.successor_origins, self._allow_http())
        return origins

    @api.constrains('base_url', 'successor_origins', 'api_path')
    def _check_values(self):
        import re
        for rec in self:
            origin = rec._origin()
            origins, bad = logic.parse_origins(rec.successor_origins, rec._allow_http())
            if bad:
                raise ValidationError(_('Not an acceptable server address: %s', ', '.join(bad[:3])))
            if len(origins) > logic.MAX_ALLOWED_ORIGINS - 1:
                raise ValidationError(_('At most %d successor addresses.',
                                        logic.MAX_ALLOWED_ORIGINS - 1))
            if origin in origins:
                raise ValidationError(_('The current address cannot also be a successor.'))
            if not re.match(API_PATH_RE, rec.api_path or '') or '//' in rec.api_path \
                    or '..' in rec.api_path:
                raise ValidationError(_('The API path is not valid.'))

    @api.depends('company_id')
    def _compute_counts(self):
        Dev, Off = self.env['secure.guard.device'], self.env['secure.guard.office']
        for rec in self:
            rec.device_count = Dev.search_count([('company_id', '=', rec.company_id.id)])
            rec.office_count = Off.search_count([('company_id', '=', rec.company_id.id)])

    @api.depends('last_check_json')
    def _compute_check_html(self):
        from markupsafe import Markup, escape
        icon = {'ok': '✔', 'info': 'ℹ', 'warn': '⚠', 'fail': '✖'}
        for rec in self:
            try:
                checks = json.loads(rec.last_check_json or '[]')
            except ValueError:
                checks = []
            rows = Markup('').join(
                Markup('<li><b>%s %s</b> - %s</li>') % (
                    icon.get(c.get('status'), '?'), escape(c.get('label', '')),
                    escape(c.get('detail', ''))) for c in checks)
            rec.check_html = Markup('<ul class="list-unstyled">%s</ul>') % rows if checks else False

    # ------------------------------------------------------------------ create / write rules
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'base_url' in vals:
                vals['base_url'] = self._norm(vals['base_url'])
            if vals.get('successor_origins'):
                vals['successor_origins'] = '\n'.join(logic.parse_origins(
                    vals['successor_origins'], self._allow_http())[0])
            if not self.env.su:
                vals.pop('deployment_id', None)
        return super().create(vals_list)

    def write(self, vals):
        if 'deployment_id' in vals and not self.env.su:
            raise AccessError(_('The deployment ID is permanent and cannot be changed.'))
        if 'company_id' in vals:
            raise UserError(_('A deployment profile cannot be moved to another company.'))
        if 'successor_origins' in vals and vals['successor_origins']:
            vals['successor_origins'] = '\n'.join(logic.parse_origins(
                vals['successor_origins'], self._allow_http())[0])
        if 'base_url' not in vals:
            return super().write(vals)
        new = self._norm(vals['base_url'])
        for rec in self:
            old = rec._origin()
            one = dict(vals, base_url=new)
            if new != old:
                announced = logic.parse_origins(
                    vals.get('successor_origins', rec.successor_origins), rec._allow_http())[0]
                if new not in announced:
                    raise UserError(_(
                        'Installed software only follows a server address that was announced '
                        'first. Add %(new)s under "Authorised successor addresses", save, give '
                        'installations time to connect, then change the server address.',
                        new=new))
                keep = [o for o in announced if o != new] + [old]
                one['successor_origins'] = '\n'.join(keep)
                rec.message_post(body=_('Server address changed from %(old)s to %(new)s.',
                                        old=old, new=new))
            super(SecureGuardDeployment, rec).write(one)
        return True

    def unlink(self):
        raise UserError(_('A deployment profile is permanent: installed software is bound to it.'))

    # ------------------------------------------------------------------ provisioning
    @api.model
    def _provision_for_company(self, company):
        """Create the profile for a tenant from web.base.url when that is already an https origin."""
        company = company.sudo()
        if not company.sg_tenant_slug:
            return self.browse()
        existing = self.sudo().search([('company_id', '=', company.id)], limit=1)
        if existing:
            return existing
        url = self.env['ir.config_parameter'].sudo().get_param('web.base.url') or ''
        try:
            origin = logic.normalize_origin(url, self._allow_http())
        except ValueError:
            _logger.info('Secure Guard: no https web.base.url yet; create the deployment profile '
                         'for %s by hand.', company.name)
            return self.browse()
        return self.sudo().create({'company_id': company.id, 'base_url': origin})

    @api.model
    def _provision_existing(self):
        for company in self.env['res.company'].sudo().search([('sg_tenant_slug', '!=', False)]):
            self._provision_for_company(company)

    # ------------------------------------------------------------------ identity + export
    def identity_body(self, nonce, issued_at):
        self.ensure_one()
        return logic.build_identity_body(
            self.tenant_slug, self.deployment_id, self._origin(), self._successors(),
            nonce, issued_at)

    def client_config(self):
        self.ensure_one()
        if not self.tenant_slug:
            raise UserError(_('Set the Tenant ID on the company first.'))
        return logic.client_config(self._origin(), self.api_path, self.tenant_slug,
                                   self.deployment_id)

    def action_export_client_config(self):
        self.ensure_one()
        if not self.env.user.has_group('secure_guard_device.group_device_owner'):
            raise AccessError(_('Only device owners can export client configuration.'))
        wiz = self.env['secure.guard.client.config.wizard'].create({'deployment_id': self.id})
        return {'type': 'ir.actions.act_window', 'res_model': wiz._name, 'res_id': wiz.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Client configuration')}

    # ------------------------------------------------------------------ diagnostics (server)
    def action_run_diagnostics(self):
        for rec in self:
            rec.run_diagnostics()
        return True

    def run_diagnostics(self):
        """Server-side health of this deployment. Read-only apart from storing the result.
        Never returns secrets: only states, counts and host names."""
        self.ensure_one()
        env = self.env
        icp = env['ir.config_parameter'].sudo()
        company = self.company_id.sudo()
        checks = []

        def add(cid, label, status, detail):
            checks.append({'id': cid, 'label': label, 'status': status, 'detail': detail})

        # tenant + keys
        add('tenant', _('Tenant ID'), 'ok' if company.sg_tenant_slug else 'fail',
            company.sg_tenant_slug or _('The company has no Tenant ID.'))
        add('signing', _('Signing key'), 'ok' if company.sg_signing_key_id else 'warn',
            _('Present (key %s).', company.sg_signing_key_id) if company.sg_signing_key_id
            else _('Created at the first licence activation. Installations cannot bind until then.'))
        from odoo.addons.secure_guard_license.models import crypto
        for name in ('SG_FIELD_ENCRYPTION_KEY', 'SG_LICENSE_HMAC_KEY'):
            try:
                crypto.load_secret(name)
                add('secret_' + name.lower(), _('Server secret %s', name), 'ok', _('Configured.'))
            except Exception:  # noqa: BLE001 - any failure = not configured
                add('secret_' + name.lower(), _('Server secret %s', name), 'fail',
                    _('Not configured in the server environment.'))
        # address
        try:
            origin = self._origin()
            add('address', _('Server address'), 'ok', origin)
            web = icp.get_param('web.base.url') or ''
            try:
                same = logic.normalize_origin(web, self._allow_http()) == origin
            except ValueError:
                same = False
            add('web_base_url', _('Odoo web.base.url'), 'ok' if same else 'warn',
                _('Matches the server address.') if same else _(
                    'Differs from the server address above (Odoo links and e-mails use '
                    'web.base.url).'))
        except ValidationError as exc:
            add('address', _('Server address'), 'fail', str(exc))
        add('https', _('HTTPS enforcement'),
            'fail' if icp.get_param('secure_guard_license.allow_insecure_http') == '1' else 'ok',
            _('Insecure HTTP is allowed for the API (development setting).')
            if icp.get_param('secure_guard_license.allow_insecure_http') == '1'
            else _('The API refuses plain HTTP.'))
        # proxy / observed addresses
        Dev = env['secure.guard.device'].sudo()
        recent = Dev.search([('company_id', '=', company.id), ('public_ip', '!=', False)],
                            order='last_connection desc', limit=50).mapped('public_ip')
        hint = logic.proxy_hint(recent, bool(odoo_config.get('proxy_mode')))
        add('proxy', _('Public IP observation'), hint,
            {'ok': _('Devices appear with public addresses.'),
             'info': _('Not enough connections yet to judge.'),
             'warn': _('Many devices show private addresses although proxy_mode is on: check '
                       'that the reverse proxy sends X-Forwarded-For and is the only way in.'),
             'fail': _('Many devices show private addresses and proxy_mode is off: behind a '
                       'reverse proxy, set proxy_mode = True in odoo.conf, otherwise every '
                       'device looks like it is at the proxy.')}[hint])
        # database + jobs
        t0 = time.monotonic()
        env.cr.execute('SELECT 1')
        ms = int((time.monotonic() - t0) * 1000)
        add('database', _('Database'), 'ok' if ms < 500 else 'warn', _('Answered in %d ms.', ms))
        stopped = env['ir.cron'].sudo().with_context(active_test=False).search_count(
            [('cron_name', 'ilike', 'Secure Guard'), ('active', '=', False)])
        add('crons', _('Scheduled jobs'), 'warn' if stopped else 'ok',
            _('%d Secure Guard scheduled job(s) are switched off.', stopped) if stopped
            else _('All Secure Guard jobs are active.'))
        # licences / devices / offices
        Lic = env['secure.guard.license'].sudo()
        soon = Lic.search_count([('company_id', '=', company.id), ('state', '=', 'active'),
                                 ('expires_on', '!=', False),
                                 ('expires_on', '<=', fields.Date.add(fields.Date.today(), days=14))])
        add('licences', _('Licences'), 'warn' if soon else 'ok',
            _('%d licence(s) expire within 14 days.', soon) if soon else _('No licence expires within 14 days.'))
        no_office = Dev.search_count([('company_id', '=', company.id), ('office_id', '=', False),
                                      ('state', 'in', ('approved', 'suspended'))])
        add('offices_assigned', _('Office assignment'), 'info' if no_office else 'ok',
            _('%d computer(s) have no office.', no_office) if no_office else _('Every computer has an office.'))
        Gw, Off = env['secure.guard.vpn.gateway'].sudo(), env['secure.guard.office'].sudo()
        bad_gw = Gw.search_count([('company_id', '=', company.id), ('state', '=', 'active'),
                                  ('egress_ranges', 'in', (False, ''))])
        add('gateways', _('VPN gateways'), 'warn' if bad_gw else 'ok',
            _('%d active gateway(s) list no egress addresses.', bad_gw) if bad_gw
            else _('Active gateways have egress addresses.'))
        orphan = Off.search_count([('company_id', '=', company.id), ('egress_policy', '=', 'expected'),
                                   ('vpn_gateway_ids', '=', False)])
        add('office_egress', _('Offices expecting a gateway'), 'warn' if orphan else 'ok',
            _('%d office(s) expect a static egress address but have no gateway.', orphan) if orphan
            else _('Consistent.'))
        status = logic.overall(checks)
        self.sudo().with_context(tracking_disable=True).write({
            'last_check_at': fields.Datetime.now(), 'last_check_status': status,
            'last_check_json': json.dumps(checks, ensure_ascii=False)})
        return checks

    @api.model
    def _cron_diagnostics(self):
        for rec in self.sudo().search([]):
            try:
                with self.env.cr.savepoint():
                    rec.run_diagnostics()
            except Exception:  # noqa: BLE001 - one broken tenant must not stop the rest
                _logger.exception('Secure Guard diagnostics failed for deployment %s', rec.id)
