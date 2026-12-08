# -*- coding: utf-8 -*-
"""Runs WITHOUT Odoo:  python3 odoo-addons/secure_guard_monitoring/tests/test_monitor_logic_standalone.py

Covers the pure monitoring rules and the shared cross-language vectors that the Windows and macOS
agents also execute (shared/test-vectors/monitoring-protocol.json)."""
import importlib.util
import json
import pathlib
import re
import unittest
from datetime import datetime

HERE = pathlib.Path(__file__).resolve()
ADDONS = HERE.parents[2]
ROOT = ADDONS.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ml = _load('monitor_logic', ADDONS / 'secure_guard_monitoring/models/monitor_logic.py')
dl = _load('device_logic', ADDONS / 'secure_guard_device/models/device_logic.py')
V = json.loads((ROOT / 'shared/test-vectors/monitoring-protocol.json').read_text('utf-8'))
NOW = datetime.strptime(V['now'], '%Y-%m-%dT%H:%M:%SZ')
ALL = {c: {} for c in ('app_usage', 'domain', 'activity', 'session', 'usb', 'network', 'alert')}


def event(cat, data, n=1, at='2026-11-23T07:30:00Z'):
    return {'event_id': 'ev%014d' % n, 'category': cat, 'occurred_at': at, 'data': data}


class Vectors(unittest.TestCase):
    def test_extract_domain(self):
        for c in V['extract_domain']:
            self.assertEqual(ml.extract_domain(c['url']), c['domain'], c['url'])

    def test_normalize_domain(self):
        for c in V['normalize_domain']:
            self.assertEqual(ml.normalize_domain(c['host']), c['domain'], c['host'])

    def test_exclusions(self):
        for c in V['exclusions']['cases']:
            self.assertEqual(ml.is_excluded(c['domain'], V['exclusions']['list']), c['excluded'])

    def test_events(self):
        for c in V['events']:
            try:
                out = ml.validate_event(c['event'], NOW, c['enabled'])
                out['occurred_at'] = out['occurred_at'].strftime('%Y-%m-%dT%H:%M:%SZ')
                self.assertTrue(c['ok'], c['name'])
                self.assertEqual(out, c['clean'], c['name'])
            except ml.EventError as exc:
                self.assertFalse(c['ok'], c['name'])
                self.assertEqual(exc.code, c['error'], c['name'])

    def test_notice_gate(self):
        for c in V['notice_gate']:
            self.assertEqual(ml.notice_gate(c['required'], c['policy'], c['acked']), c['open'])


class PrivacyInvariants(unittest.TestCase):
    """The schemas are a promise to the employee. These tests fail if a field that could carry
    private content is ever added."""

    FORBIDDEN = re.compile(r'title|url|path|key|text|clip|message_body|content|password|file|image|'
                           r'photo|camera|screen_data|audio|keystroke|query|cookie|token', re.I)

    def test_no_field_that_could_carry_private_content(self):
        for cat, fields_ in ml.SCHEMAS.items():
            for name in fields_:
                self.assertIsNone(self.FORBIDDEN.search(name), '%s.%s' % (cat, name))

    def test_only_free_text_fields_are_bounded(self):
        for cat, fields_ in ml.SCHEMAS.items():
            for name, (check, _req) in fields_.items():
                for junk in ('x' * 5000, '\x00bad', 'line\nbreak'):
                    try:
                        check(junk)
                        ok = True
                    except (ValueError, TypeError):
                        ok = False
                    if name in ('process_name', 'app_name', 'account', 'name', 'message'):
                        self.assertFalse(ok, '%s.%s accepted %r' % (cat, name, junk[:10]))

    def test_screenshot_and_camera_follow_the_owner_toggle_and_the_gates(self):
        # Phase 08: both exist, but only when an owner turned them on, the computer is approved
        # and the employee notice exists - exactly like every other monitoring category.
        toggles = {'screenshot': True, 'camera': True}
        self.assertEqual(ml.enabled_categories(toggles, 'approved', True), ('camera', 'screenshot'))
        self.assertEqual(ml.enabled_categories(toggles, 'approved', False), ())
        for state in ('pending', 'suspended', 'revoked'):
            self.assertEqual(ml.enabled_categories(toggles, state, True), ())
        self.assertEqual(ml.enabled_categories({'screenshot': False, 'camera': False}, 'approved', True), ())
        # The camera has no event schema at all: nothing can be "reported" by it.
        self.assertNotIn('camera', ml.SCHEMAS)
        self.assertIn('screenshot', dl.SUPPORTED_CATEGORIES)
        self.assertIn('camera', dl.SUPPORTED_CATEGORIES)

    def test_every_event_category_has_a_label_and_a_schema(self):
        for c in ml.EVENT_CATEGORIES:
            self.assertIn(c, ml.SCHEMAS)
            self.assertIn(c, ml.CATEGORY_LABELS)


class Permissions(unittest.TestCase):
    TOGGLES = {'health': True, 'app_usage': True, 'domain': False, 'usb': True}

    def test_nothing_unless_approved(self):
        for state in ('pending', 'suspended', 'revoked'):
            self.assertEqual(ml.enabled_categories(self.TOGGLES, state, True), ())

    def test_no_activity_without_notice(self):
        self.assertEqual(ml.enabled_categories(self.TOGGLES, 'approved', False), ('health',))

    def test_toggles_decide(self):
        self.assertEqual(ml.enabled_categories(self.TOGGLES, 'approved', True),
                         ('app_usage', 'health', 'usb'))

    def test_policy_carries_only_what_is_enabled(self):
        body = dl.build_policy_body(
            'acme-test', 'a' * 32, 4, NOW, 72, 60, 300,
            enabled_categories=('health', 'app_usage', 'domain', 'activity', 'screenshot'),
            category_options={'app_usage': {'interval_seconds': 15},
                              'activity': {'interval_seconds': 15, 'idle_threshold_seconds': 300},
                              'domain': {'exclude': ['b.net', 'a.net', 'a.net']}},
            notice_version=2, notice_ack_required=True, retention_days=90)
        cats = body['categories']
        self.assertTrue(cats['app_usage']['enabled'] and cats['domain']['enabled'])
        self.assertEqual(cats['domain']['exclude'], ['a.net', 'b.net'])
        self.assertEqual(cats['activity']['idle_threshold_seconds'], 300)
        self.assertTrue(cats['screenshot']['enabled'])       # Phase 08: permitted when asked for
        self.assertFalse(cats['camera']['enabled'])          # not asked for -> off
        self.assertFalse(cats['usb']['enabled'])
        self.assertEqual((body['notice_version'], body['notice_ack_required'], body['retention_days']),
                         (2, True, 90))

    def test_policy_floors(self):
        body = dl.build_policy_body('t', 'a' * 32, 1, NOW, 72, 60, 300, enabled_categories=('app_usage',),
                                    category_options={'app_usage': {'interval_seconds': 1}})
        self.assertEqual(body['categories']['app_usage']['interval_seconds'], 30)

    def test_data_endpoints_are_approval_gated(self):
        for ep in ('events', 'notice', 'notice_ack'):
            self.assertIn(ep, dl.DATA_ENDPOINTS)


class Batch(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(ml.validate_batch({'batch_id': 'b' * 20, 'events': [{}]})[0], 'b' * 20)
        for bad in (None, [], {'events': []}, {'events': 'x'}, {'events': [{}], 'x': 1},
                    {'events': [{}], 'batch_id': 'no'}, {'events': [{}] * (ml.MAX_BATCH_EVENTS + 1)}):
            with self.assertRaises(ValueError):
                ml.validate_batch(bad)
        ml.validate_batch({'events': [{}] * ml.MAX_BATCH_EVENTS})

    def test_event_not_a_dict(self):
        for bad in (None, 5, 'x', [], [1]):
            with self.assertRaises(ml.EventError):
                ml.validate_event(bad, NOW, ALL)

    def test_exclusion_text(self):
        good, bad = ml.parse_exclusion_text('Bank.Example.com\nwebmail.net.org, bad host;10.0.0.1')
        self.assertEqual(good, ['bank.example.com', 'webmail.net.org'])
        self.assertEqual(bad, ['bad', 'host', '10.0.0.1'])

    def test_summary(self):
        self.assertEqual(ml.summarize_results([{'status': 'accepted'}, {'status': 'duplicate'},
                                               {'status': 'rejected'}, {'status': 'accepted'}]),
                         {'accepted': 2, 'duplicate': 1, 'rejected': 1})

    def test_duration_cap(self):
        with self.assertRaises(ml.EventError) as cm:
            ml.validate_event(event('activity', {'state': 'active', 'duration_seconds': 86401}), NOW, ALL)
        self.assertEqual(cm.exception.code, 'bad_field:duration_seconds')

    def test_unicode_and_control_in_free_text(self):
        e = ml.validate_event(event('app_usage', {'process_name': 'Notepad++.exe', 'app_name': 'Café ☕',
                                                  'duration_seconds': 30}), NOW, ALL)
        self.assertEqual(e['data']['app_name'], 'Café ☕')
        with self.assertRaises(ml.EventError):
            ml.validate_event(event('app_usage', {'process_name': 'a.exe\x07', 'duration_seconds': 30}), NOW, ALL)


if __name__ == '__main__':
    unittest.main(verbosity=1)
