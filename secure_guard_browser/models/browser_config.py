# -*- coding: utf-8 -*-
import re
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.secure_guard_license.models.errors import SGError

DOMAIN_RE = re.compile(r'^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$|^localhost$')


def check_https_url(value):
    """True for an absolute https URL without credentials or whitespace."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return bool(parts.scheme == 'https' and parts.hostname and not parts.username
                and not parts.password and not any(c.isspace() or ord(c) < 32 for c in value)
                and len(value) <= 2048)


class SecureGuardBrowserConfig(models.Model):
    """Managed browser settings that the launcher fetches after sign-in.

    Phase 04: ERP address and homepage. Phase 05: the managed browser policy (search engine,
    pop-ups, downloads, website permissions, local data retention, domain lists, locking).
    The desktop browser enforces these values; older browsers that do not know a key ignore it.
    """

    _name = 'secure.guard.browser.config'
    _description = 'Secure Guard Managed Browser Configuration'
    _inherit = ['mail.thread']

    name = fields.Char(compute='_compute_name')
    company_id = fields.Many2one('res.company', required=True, index=True, tracking=True,
                                 default=lambda self: self.env.company, ondelete='cascade')
    erp_url = fields.Char(string='ERP address', required=True, tracking=True,
                          help='The company ERP the browser opens after sign-in (https only).')
    homepage = fields.Char(help='Defaults to the ERP address.', tracking=True)

    # ---- Phase 05: managed browser policy ------------------------------------------------------
    search_engine = fields.Selection([('duckduckgo', 'DuckDuckGo'), ('google', 'Google'), ('bing', 'Bing'),
                                      ('brave', 'Brave Search'), ('custom', 'Custom address')],
                                     default='duckduckgo', required=True, tracking=True)
    custom_search_url = fields.Char(help='https address containing %s once, e.g. https://search.example.com/?q=%s')
    allow_user_search_engine = fields.Boolean(default=True, string='Users may change the search engine')
    allow_user_homepage = fields.Boolean(default=False, string='Users may change the home page')
    popups = fields.Selection([('block', 'Block pop-ups (links opening a new tab still work)'),
                               ('open_as_tab', 'Open pop-ups as tabs')], default='block', required=True)
    max_tabs = fields.Integer(default=20, string='Maximum open tabs')

    downloads_enabled = fields.Boolean(default=True, string='Downloads allowed')
    download_ask_location = fields.Boolean(default=True, string='Ask where to save')
    download_blocked_extensions = fields.Char(
        string='Blocked file types', help='Comma-separated, without dots. Empty = built-in list of '
        'executable and script types (exe, msi, bat, ps1, js, dmg, ...). Set to "none" to block nothing.')
    download_max_size_mb = fields.Integer(string='Maximum download size (MB)', help='0 = no limit.')

    perm_geolocation = fields.Selection([('deny', 'Block'), ('ask', 'Ask each time')], default='deny', string='Location')
    perm_notifications = fields.Selection([('deny', 'Block'), ('ask', 'Ask each time')], default='deny', string='Notifications')
    perm_media = fields.Selection([('deny', 'Block'), ('ask', 'Ask each time')], default='deny', string='Camera & microphone')
    perm_clipboard_read = fields.Selection([('deny', 'Block'), ('ask', 'Ask each time')], default='deny', string='Read clipboard')
    perm_fullscreen = fields.Selection([('deny', 'Block'), ('ask', 'Ask each time'), ('allow', 'Allow')], default='allow', string='Full screen')
    perm_clipboard_write = fields.Selection([('deny', 'Block'), ('allow', 'Allow')], default='allow', string='Copy to clipboard')

    cookie_retention = fields.Selection([('session', 'Delete when the browser closes (recommended)'),
                                         ('days', 'Keep for a number of days (per user, this computer)')],
                                        default='session', required=True)
    cookie_days = fields.Integer(default=1)
    history_days = fields.Integer(default=0, help='0 = browsing history is not recorded at all.')
    clear_cache_on_close = fields.Boolean(default=True)

    allowed_domains = fields.Text(help='One domain per line. When set, ONLY these sites (and the ERP) can be opened.')
    blocked_domains = fields.Text(help='One domain per line. Subdomains are included.')
    idle_lock_minutes = fields.Integer(default=15, help='Lock the browser after this many minutes without activity. 0 = off.')
    lock_on_screen_lock = fields.Boolean(default=True, string='Lock when the screen locks or the computer sleeps')

    _sql_constraints = [
        ('company_uniq', 'unique(company_id)', 'There is already a browser configuration for '
                                               'this company.'),
        ('max_tabs_range', 'CHECK(max_tabs BETWEEN 2 AND 50)', 'Maximum tabs must be between 2 and 50.'),
        ('cookie_days_range', 'CHECK(cookie_days BETWEEN 0 AND 90)', 'Cookie retention must be 0-90 days.'),
        ('history_days_range', 'CHECK(history_days BETWEEN 0 AND 365)', 'History retention must be 0-365 days.'),
        ('idle_lock_range', 'CHECK(idle_lock_minutes BETWEEN 0 AND 480)', 'Idle lock must be 0-480 minutes.'),
        ('dl_size_range', 'CHECK(download_max_size_mb BETWEEN 0 AND 102400)', 'Download limit is out of range.'),
    ]

    @api.depends('company_id')
    def _compute_name(self):
        for rec in self:
            rec.name = _('Browser configuration - %s') % (rec.company_id.name or '')

    @api.constrains('erp_url', 'homepage')
    def _check_urls(self):
        for rec in self:
            for fname in ('erp_url', 'homepage'):
                value = rec[fname]
                if value and not check_https_url(value.strip()):
                    raise ValidationError(_(
                        '%s must be a full https:// address without a user name or password.')
                        % rec._fields[fname].string)

    @api.constrains('search_engine', 'custom_search_url')
    def _check_search(self):
        for rec in self:
            if rec.search_engine == 'custom':
                u = (rec.custom_search_url or '').strip()
                if u.count('%s') != 1 or not check_https_url(u.replace('%s', 'test')):
                    raise ValidationError(_('A custom search address must be an https address containing %s exactly once.'))

    @api.constrains('allowed_domains', 'blocked_domains')
    def _check_domains(self):
        for rec in self:
            for fname in ('allowed_domains', 'blocked_domains'):
                for d in self._lines(rec[fname]):
                    if not DOMAIN_RE.match(d):
                        raise ValidationError(_('"%s" is not a valid domain name (use e.g. example.com).') % d)

    @api.model
    def _lines(self, text):
        out = []
        for line in (text or '').replace(',', '\n').splitlines():
            d = line.strip().lower().lstrip('*.').rstrip('.')
            if d and d not in out:
                out.append(d)
        return out

    def _policy_dict(self):
        self.ensure_one()
        ext = (self.download_blocked_extensions or '').strip().lower()
        downloads = {'enabled': self.downloads_enabled, 'ask_location': self.download_ask_location,
                     'max_size_mb': self.download_max_size_mb}
        if ext == 'none':
            downloads['blocked_extensions'] = []
        elif ext:
            downloads['blocked_extensions'] = [e.strip().lstrip('.') for e in ext.split(',') if e.strip()]
        return {
            'search_engine': self.search_engine,
            'custom_search_url': (self.custom_search_url or '').strip() if self.search_engine == 'custom' else None,
            'allow_user_search_engine': self.allow_user_search_engine,
            'allow_user_homepage': self.allow_user_homepage,
            'popups': self.popups, 'max_tabs': self.max_tabs, 'downloads': downloads,
            'permissions': {'geolocation': self.perm_geolocation, 'notifications': self.perm_notifications,
                            'media': self.perm_media, 'clipboard_read': self.perm_clipboard_read,
                            'fullscreen': self.perm_fullscreen, 'clipboard_write': self.perm_clipboard_write},
            'retention': {'cookies': self.cookie_retention, 'cookie_days': self.cookie_days,
                          'history_days': self.history_days, 'clear_cache_on_close': self.clear_cache_on_close},
            'navigation': {'allowed_domains': self._lines(self.allowed_domains),
                           'blocked_domains': self._lines(self.blocked_domains)},
            'idle_lock_minutes': self.idle_lock_minutes, 'lock_on_screen_lock': self.lock_on_screen_lock,
        }

    @api.model
    def client_config(self, company):
        """-> {'erp_url', 'homepage', 'policy'} for the browser, or a 409 when not configured."""
        rec = self.sudo().search([('company_id', '=', company.id)], limit=1)
        if not rec or not rec.erp_url:
            raise SGError('sg.browser.not_configured',
                          'The browser has not been configured by your administrator.', 409)
        return {'erp_url': rec.erp_url.strip(),
                'homepage': (rec.homepage or rec.erp_url).strip(),
                'policy': rec._policy_dict()}
