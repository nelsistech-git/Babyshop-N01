# -*- coding: utf-8 -*-
from odoo.exceptions import ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .common import BrowserCommon


@tagged('post_install', '-at_install')
class TestBrowserPolicy(BrowserCommon):
    """Phase 05: the managed browser policy delivered by GET /browser/config."""

    def cfg(self):
        return self.env['secure.guard.browser.config'].sudo().search(
            [('company_id', '=', self.company.id)], limit=1)

    def test_defaults_are_the_safe_ones(self):
        pol = self.env['secure.guard.browser.config'].client_config(self.company)['policy']
        self.assertEqual(pol['popups'], 'block')
        self.assertEqual(pol['retention'], {'cookies': 'session', 'cookie_days': 1,
                                            'history_days': 0, 'clear_cache_on_close': True})
        self.assertEqual(pol['permissions']['media'], 'deny')
        self.assertEqual(pol['permissions']['geolocation'], 'deny')
        self.assertTrue(pol['downloads']['enabled'])
        self.assertNotIn('blocked_extensions', pol['downloads'])  # empty -> browser uses its built-in list
        self.assertEqual(pol['navigation'], {'allowed_domains': [], 'blocked_domains': []})
        self.assertEqual(pol['idle_lock_minutes'], 15)

    def test_values_flow_to_the_client(self):
        self.cfg().write({
            'search_engine': 'custom', 'custom_search_url': 'https://search.example.test/?q=%s',
            'allow_user_homepage': True, 'popups': 'open_as_tab', 'download_blocked_extensions': '.exe, MSI',
            'download_max_size_mb': 50, 'perm_media': 'ask', 'cookie_retention': 'days', 'cookie_days': 3,
            'history_days': 7, 'allowed_domains': '*.Example.com\nexample.com\nerp.example.test',
            'blocked_domains': 'evil.org', 'idle_lock_minutes': 5})
        pol = self.env['secure.guard.browser.config'].client_config(self.company)['policy']
        self.assertEqual(pol['search_engine'], 'custom')
        self.assertEqual(pol['custom_search_url'], 'https://search.example.test/?q=%s')
        self.assertEqual(pol['downloads']['blocked_extensions'], ['exe', 'msi'])
        self.assertEqual(pol['downloads']['max_size_mb'], 50)
        self.assertEqual(pol['permissions']['media'], 'ask')
        self.assertEqual((pol['retention']['cookies'], pol['retention']['cookie_days']), ('days', 3))
        self.assertEqual(pol['navigation']['allowed_domains'], ['example.com', 'erp.example.test'])
        self.assertEqual(pol['navigation']['blocked_domains'], ['evil.org'])

    def test_none_disables_the_extension_list(self):
        self.cfg().write({'download_blocked_extensions': 'none'})
        pol = self.env['secure.guard.browser.config'].client_config(self.company)['policy']
        self.assertEqual(pol['downloads']['blocked_extensions'], [])

    @mute_logger('odoo.sql_db')
    def test_invalid_values_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.cfg().write({'search_engine': 'custom', 'custom_search_url': 'http://insecure.example.test/?q=%s'})
        with self.assertRaises(ValidationError):
            self.cfg().write({'search_engine': 'custom', 'custom_search_url': 'https://x.example.test/'})  # no %s
        with self.assertRaises(ValidationError):
            self.cfg().write({'blocked_domains': 'not a domain'})
        with self.assertRaises(ValidationError):
            self.cfg().write({'allowed_domains': 'https://example.com/path'})

    def test_no_policy_for_other_company(self):
        # tenant isolation: another company's config is unaffected and unreachable from this company's call
        self.cfg().write({'popups': 'open_as_tab'})
        other = self.env['secure.guard.browser.config'].sudo().search([('company_id', '=', self.company2.id)])
        self.assertFalse(other.filtered(lambda c: c.popups == 'open_as_tab'))
