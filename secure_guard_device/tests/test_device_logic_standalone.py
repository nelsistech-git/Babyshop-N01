# -*- coding: utf-8 -*-
"""Runs WITHOUT Odoo:  python3 odoo-addons/secure_guard_device/tests/test_device_logic_standalone.py

Covers the pure rules (state machine, policy body, releases, offices, health sample) and checks
the shared cross-language vectors against the server crypto module. The Odoo-level tests are in
test_device_registry.py / test_device_api.py and need an Odoo 17 test run.
"""
import base64
import hashlib
import importlib.util
import json
import pathlib
import unittest
from datetime import datetime, timedelta

HERE = pathlib.Path(__file__).resolve()
ADDONS = HERE.parents[2]
ROOT = ADDONS.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


logic = _load('device_logic', ADDONS / 'secure_guard_device/models/device_logic.py')
office_logic = _load('office_logic', ADDONS / 'secure_guard_network/models/office_logic.py')
crypto = _load('sg_crypto', ADDONS / 'secure_guard_license/models/crypto.py')
VECTORS = json.loads((ROOT / 'shared/test-vectors/agent-protocol.json').read_text('utf-8'))
NOW = datetime(2026, 11, 23, 8, 0, 0)


class StateMachine(unittest.TestCase):
    def test_every_owner_path(self):
        self.assertEqual(logic.check_transition('approve', 'pending'), ('approved', 'owner'))
        self.assertEqual(logic.check_transition('reject', 'pending'), ('revoked', 'owner'))
        self.assertEqual(logic.check_transition('suspend', 'approved'), ('suspended', 'manager'))
        self.assertEqual(logic.check_transition('resume', 'suspended'), ('approved', 'owner'))
        self.assertEqual(logic.check_transition('reinstate', 'revoked'), ('pending', 'owner'))
        for s in ('pending', 'approved', 'suspended'):
            self.assertEqual(logic.check_transition('revoke', s), ('revoked', 'owner'))

    def test_illegal_paths_are_refused(self):
        bad = [('approve', 'approved'), ('approve', 'revoked'), ('approve', 'suspended'),
               ('suspend', 'pending'), ('suspend', 'revoked'), ('resume', 'approved'),
               ('resume', 'revoked'), ('revoke', 'revoked'), ('reinstate', 'approved'),
               ('reject', 'approved'), ('nonsense', 'pending')]
        for action, state in bad:
            with self.assertRaises(logic.TransitionError, msg=(action, state)):
                logic.check_transition(action, state)

    def test_only_owner_can_grant_collection(self):
        # Anything that turns data collection ON or restores it needs the owner level.
        for action in ('approve', 'resume', 'reinstate'):
            self.assertEqual(logic.TRANSITIONS[action][2], 'owner')

    def test_revoked_cannot_reach_approved_directly(self):
        # revoked -> pending (reinstate) -> approved: a revoked PC always needs a fresh approval.
        self.assertEqual(logic.check_transition('reinstate', 'revoked')[0], 'pending')
        with self.assertRaises(logic.TransitionError):
            logic.check_transition('approve', 'revoked')

    def test_display_status(self):
        self.assertEqual(logic.display_status('approved', 'online'), 'approved')
        self.assertEqual(logic.display_status('approved', 'offline'), 'offline')
        self.assertEqual(logic.display_status('pending', 'offline'), 'pending')
        self.assertEqual(logic.display_status('suspended', 'offline'), 'suspended')
        self.assertEqual(logic.display_status('revoked', 'offline'), 'revoked')

    def test_stale(self):
        self.assertTrue(logic.is_stale(None, NOW, 300))
        self.assertFalse(logic.is_stale(NOW - timedelta(seconds=299), NOW, 300))
        self.assertTrue(logic.is_stale(NOW - timedelta(seconds=301), NOW, 300))

    def test_only_approved_may_send_data(self):
        self.assertTrue(logic.may_send_data('approved'))
        for s in ('pending', 'suspended', 'revoked', 'offline', '', None):
            self.assertFalse(logic.may_send_data(s))


class Policy(unittest.TestCase):
    def body(self, **kw):
        args = dict(tenant='acme-test', device_id='a' * 32, version=1, now=NOW,
                    validity_hours=72, heartbeat_seconds=60, health_interval_seconds=300)
        args.update(kw)
        return logic.build_policy_body(**args)

    def test_shape_matches_schema(self):
        schema = json.loads((ROOT / 'shared/schemas/policy.schema.json').read_text())
        body = self.body()
        for key in schema['properties']['body']['required']:
            self.assertIn(key, body)
        self.assertEqual(set(body['categories']), set(schema['properties']['body'][
            'properties']['categories']['properties']))

    def test_default_enables_health_only(self):
        cats = self.body()['categories']
        self.assertTrue(cats['health']['enabled'])
        self.assertEqual(cats['health']['interval_seconds'], 300)
        for name in ('session', 'app_usage', 'domain', 'activity', 'usb', 'network', 'alert',
                     'screenshot', 'camera'):
            self.assertEqual(cats[name], {'enabled': False})

    def test_unknown_category_cannot_be_enabled(self):
        cats = self.body(enabled_categories=('health', 'keylogger', 'usb'))['categories']
        self.assertNotIn('keylogger', cats)
        self.assertTrue(cats['usb']['enabled'])

    def test_screenshot_and_camera_carry_their_options_only_when_enabled(self):
        opts = {'screenshot': {'interval_seconds': 600, 'max_dimension': 1280, 'jpeg_quality': 60,
                               'skip_processes': ['b.exe', 'a.exe', 'a.exe']},
                'camera': {'max_session_seconds': 300}}
        cats = self.body(enabled_categories=('health', 'screenshot', 'camera'), category_options=opts)['categories']
        self.assertEqual(cats['screenshot'], {'enabled': True, 'interval_seconds': 600, 'max_dimension': 1280,
                                              'jpeg_quality': 60, 'skip_processes': ['a.exe', 'b.exe']})
        self.assertEqual(cats['camera'], {'enabled': True, 'max_session_seconds': 300})
        off = self.body(enabled_categories=('health',), category_options=opts)['categories']
        self.assertEqual(off['screenshot'], {'enabled': False})      # options never leak when disabled
        self.assertEqual(off['camera'], {'enabled': False})

    def test_screenshot_interval_floor_is_a_minute(self):
        cats = self.body(enabled_categories=('health', 'screenshot'),
                         category_options={'screenshot': {'interval_seconds': 31}})['categories']
        self.assertEqual(cats['screenshot']['interval_seconds'], 60)

    def test_floors(self):
        body = self.body(heartbeat_seconds=1, health_interval_seconds=1)
        self.assertEqual(body['heartbeat_seconds'], 30)
        self.assertEqual(body['categories']['health']['interval_seconds'], 30)

    def test_version_ignores_validity_window(self):
        a = self.body(version=1)
        b = self.body(version=9, now=NOW + timedelta(hours=30))
        self.assertEqual(logic.policy_content(a), logic.policy_content(b))
        c = self.body(heartbeat_seconds=120)
        self.assertNotEqual(logic.policy_content(a), logic.policy_content(c))

    def test_resign_when_half_gone(self):
        body = self.body()
        self.assertFalse(logic.policy_needs_resign(body['not_after'], NOW + timedelta(hours=10), 72))
        self.assertTrue(logic.policy_needs_resign(body['not_after'], NOW + timedelta(hours=40), 72))

    def test_canonical_and_signature_roundtrip(self):
        priv, pub = crypto.generate_keypair()
        signed = crypto.sign_lease(priv, crypto.key_id_for(pub), self.body())
        self.assertTrue(crypto.verify_bytes(
            pub, crypto.canonical_json(signed['body']).encode(), signed['signature']))
        signed['body']['categories']['camera']['enabled'] = True
        self.assertFalse(crypto.verify_bytes(
            pub, crypto.canonical_json(signed['body']).encode(), signed['signature']))


class Releases(unittest.TestCase):
    R = [
        {'id': 1, 'platform': 'windows', 'channel': 'stable', 'version': '1.0.0', 'state': 'published'},
        {'id': 2, 'platform': 'windows', 'channel': 'stable', 'version': '1.10.0', 'state': 'published'},
        {'id': 3, 'platform': 'windows', 'channel': 'stable', 'version': '1.9.0', 'state': 'published'},
        {'id': 4, 'platform': 'windows', 'channel': 'stable', 'version': '2.0.0', 'state': 'draft'},
        {'id': 5, 'platform': 'macos', 'channel': 'stable', 'version': '3.0.0', 'state': 'published'},
        {'id': 6, 'platform': 'windows', 'channel': 'beta', 'version': '9.0.0', 'state': 'published'},
        {'id': 7, 'platform': 'windows', 'channel': 'stable', 'version': 'oops', 'state': 'published'},
    ]

    def test_numeric_not_lexical_ordering(self):
        rel, mandatory = logic.select_release(self.R, 'windows', '1.0.0')
        self.assertEqual(rel['id'], 2)           # 1.10.0 beats 1.9.0
        self.assertFalse(mandatory)

    def test_drafts_other_platform_other_channel_and_garbage_ignored(self):
        rel, _ = logic.select_release(self.R, 'windows', '1.10.0')
        self.assertIsNone(rel)
        self.assertEqual(logic.select_release(self.R, 'macos', '1.0.0')[0]['id'], 5)

    def test_never_offers_downgrade_or_same(self):
        self.assertIsNone(logic.select_release(self.R, 'windows', '1.10.0')[0])
        self.assertIsNone(logic.select_release(self.R, 'windows', '5.0.0')[0])

    def test_mandatory_by_min_version(self):
        rels = [{'id': 1, 'platform': 'windows', 'channel': 'stable', 'version': '2.0.0',
                 'state': 'published', 'min_version': '1.5.0'}]
        self.assertTrue(logic.select_release(rels, 'windows', '1.0.0')[1])
        self.assertFalse(logic.select_release(rels, 'windows', '1.6.0')[1])

    def test_bad_current_version_treated_as_zero(self):
        self.assertIsNotNone(logic.select_release(self.R, 'windows', 'garbage')[0])

    def test_version_parser_is_strict(self):
        for bad in ('1.0', '1.0.0.0', '01.0.0', '1.0.0-beta', '', None, '1.a.0', '99999.0.0'):
            with self.assertRaises(ValueError):
                logic.parse_version(bad)

    def test_release_body_vector_shape(self):
        want = VECTORS['signed_release']['body']
        rel = {'id': 42, 'platform': 'windows', 'channel': 'stable', 'version': '1.2.0',
               'sha256': want['sha256'], 'size': 15, 'min_version': '1.0.0', 'mandatory': False}
        got = logic.release_body('acme-test', rel, datetime(2026, 11, 23, 8, 0, 0))
        self.assertEqual(got, want)


class Offices(unittest.TestCase):
    OFFICES = [(1, '203.0.113.0/24'), (2, '203.0.113.64/26\n198.51.100.7'), (3, '2001:db8::/32')]

    def test_longest_prefix_wins(self):
        self.assertEqual(office_logic.match_office('203.0.113.70', self.OFFICES), 2)
        self.assertEqual(office_logic.match_office('203.0.113.5', self.OFFICES), 1)
        self.assertEqual(office_logic.match_office('198.51.100.7', self.OFFICES), 2)
        self.assertEqual(office_logic.match_office('2001:db8::5', self.OFFICES), 3)

    def test_private_and_garbage_never_match(self):
        offices = [(1, '10.0.0.0/8'), (2, '0.0.0.0/0')]
        for ip in ('10.1.2.3', '192.168.1.1', '127.0.0.1', '169.254.1.1', 'not-an-ip', '', None):
            self.assertIsNone(office_logic.match_office(ip, offices), ip)

    def test_bad_lines_are_reported(self):
        nets, bad = office_logic.parse_cidrs('203.0.113.0/24\nbogus\n# comment\n1.2.3.4, 5.6.7.8/99')
        self.assertEqual(len(nets), 2)
        self.assertEqual(bad, ['bogus', '5.6.7.8/99'])


class Health(unittest.TestCase):
    def sample(self, **kw):
        s = {'collected_at': '2026-11-23T07:59:00Z', 'uptime_seconds': 3600,
             'disk_free_percent': 41.27, 'memory_used_percent': 63, 'cpu_load_percent': 12.5,
             'os_version': 'Windows 11 23H2', 'agent_version': '1.0.0', 'pending_reboot': False}
        s.update(kw)
        return s

    def test_ok_and_rounding(self):
        out = logic.sanitize_health(self.sample(), NOW)
        self.assertEqual(out['disk_free_percent'], 41.3)
        self.assertEqual(out['uptime_seconds'], 3600)
        self.assertEqual(out['collected_at'], datetime(2026, 11, 23, 7, 59, 0))

    def test_unknown_fields_rejected(self):
        for extra in ({'username': 'bob'}, {'running_apps': []}, {'screenshot': 'AAAA'},
                      {'ip': '1.2.3.4'}):
            with self.assertRaises(logic.HealthError, msg=extra):
                logic.sanitize_health(self.sample(**extra), NOW)

    def test_bad_values_rejected(self):
        for kw in ({'disk_free_percent': -1}, {'disk_free_percent': 101}, {'cpu_load_percent': 'x'},
                   {'uptime_seconds': True}, {'uptime_seconds': float('nan')},
                   {'memory_used_percent': float('inf')}, {'pending_reboot': 'yes'},
                   {'os_version': 'x' * 65}, {'os_version': 'a\x00b'}, {'agent_version': '1.0'},
                   {'collected_at': '2026-11-23 07:59:00'}, {'collected_at': None},
                   {'collected_at': '2026-11-23T08:10:00Z'}, {'collected_at': '2026-11-20T08:00:00Z'}):
            with self.assertRaises(logic.HealthError, msg=kw):
                logic.sanitize_health(self.sample(**kw), NOW)

    def test_non_object(self):
        for bad in (None, [], 'x', 3):
            with self.assertRaises(logic.HealthError):
                logic.sanitize_health(bad, NOW)

    def test_clean_text(self):
        self.assertEqual(logic.clean_text('  PC-01\x07 ', 128), 'PC-01')
        self.assertIsNone(logic.clean_text('', 10))
        self.assertIsNone(logic.clean_text('x' * 11, 10))
        self.assertIsNone(logic.clean_text(5, 10))


class SharedVectors(unittest.TestCase):
    """The same file is consumed by the C# and Swift test suites."""

    def test_canonical_json(self):
        for case in VECTORS['canonical_json']:
            self.assertEqual(crypto.canonical_json(case['value']), case['canonical'], case['name'])

    def test_signed_policy_and_tamper(self):
        pub = VECTORS['tenant_public_key_spki_b64']
        sp = VECTORS['signed_policy']
        self.assertEqual(sp['key_id'], VECTORS['tenant_key_id'])
        self.assertTrue(crypto.verify_bytes(
            pub, crypto.canonical_json(sp['body']).encode(), sp['signature']))
        bad = VECTORS['signed_policy_tampered']
        self.assertFalse(crypto.verify_bytes(
            pub, crypto.canonical_json(bad['body']).encode(), bad['signature']))

    def test_signed_release(self):
        pub = VECTORS['tenant_public_key_spki_b64']
        sr = VECTORS['signed_release']
        self.assertTrue(crypto.verify_bytes(
            pub, crypto.canonical_json(sr['body']).encode(), sr['signature']))

    def test_challenge_signature(self):
        ch = VECTORS['challenge']
        self.assertTrue(crypto.verify_bytes(
            VECTORS['device_public_key_spki_b64'], ch['nonce'].encode(), ch['signature_b64']))
        self.assertFalse(crypto.verify_bytes(
            VECTORS['device_public_key_spki_b64'], (ch['nonce'] + 'x').encode(), ch['signature_b64']))

    def test_device_token(self):
        t = VECTORS['device_token']
        payload = crypto.parse_token(t['token'], t['tenant_public_key_spki_b64'], t['valid_at'])
        self.assertEqual(payload['did'], 'a' * 32)
        self.assertIsNone(crypto.parse_token(t['token'], t['tenant_public_key_spki_b64'],
                                             t['expired_at']))

    def test_fingerprints_match_browser_algorithm(self):
        for fp in VECTORS['fingerprints']:
            self.assertEqual(fp['fingerprint'], hashlib.sha256(
                ('secure-guard/device/v1:' + fp['machine_id']).encode()).hexdigest())
            self.assertRegex(fp['fingerprint'], crypto.FINGERPRINT_RE)

    def test_vectors_contain_no_real_secrets(self):
        text = json.dumps(VECTORS)
        self.assertNotIn('PRIVATE KEY', text)
        self.assertIn('TEST KEYS ONLY', VECTORS['_comment'])


if __name__ == '__main__':
    unittest.main()
