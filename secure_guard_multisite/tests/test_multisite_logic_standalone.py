# -*- coding: utf-8 -*-
"""Runs WITHOUT Odoo:  python3 odoo-addons/secure_guard_multisite/tests/test_multisite_logic_standalone.py"""
import importlib.util
import json
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve()
ADDONS = HERE.parents[2]
ROOT = ADDONS.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


L = _load('multisite_logic', ADDONS / 'secure_guard_multisite/models/multisite_logic.py')
crypto = _load('sg_crypto', ADDONS / 'secure_guard_license/models/crypto.py')
V = json.loads((ROOT / 'shared/test-vectors/multisite-protocol.json').read_text(encoding='utf-8'))


class Origins(unittest.TestCase):
    def test_shared_vectors(self):
        for c in V['origin_cases']:
            try:
                got = L.normalize_origin(c['input'])
            except ValueError:
                got = None
            self.assertEqual(got, c['expect'], c['input'])

    def test_loopback_http_only_when_allowed(self):
        with self.assertRaises(ValueError):
            L.normalize_origin('http://localhost:8069')
        self.assertEqual(L.normalize_origin('http://localhost:8069', True), 'http://localhost:8069')
        with self.assertRaises(ValueError):
            L.normalize_origin('http://erp.example.com', True)

    def test_lookalike_unicode_host_is_punycode(self):
        self.assertTrue(L.normalize_origin('https://erp.exаmple.com').count('xn--') == 1)

    def test_parse_origins_dedup_and_bad(self):
        ok, bad = L.parse_origins('https://a.example.com\nHTTPS://A.example.com:443, ftp://x\n# c')
        self.assertEqual(ok, ['https://a.example.com']); self.assertEqual(bad, ['ftp://x'])


class Identity(unittest.TestCase):
    def test_body_shape_and_limits(self):
        b = L.build_identity_body('t-co', V['deployment_id'], V['origin'], [V['new_origin']] * 3 + ['https://x%d.example.com' % i for i in range(12)], V['nonce'], V['now'])
        self.assertEqual(b['allowed_origins'][0], V['origin']); self.assertLessEqual(len(b['allowed_origins']), 8)
        self.assertEqual(b['allowed_origins'].count(V['new_origin']), 1)   # de-duplicated

    def test_rejects_bad_nonce_and_deployment_id(self):
        for nonce in ('short', 'x' * 65, 'has space 1234567890', None):
            with self.assertRaises(ValueError):
                L.build_identity_body('t', V['deployment_id'], V['origin'], [], nonce, V['now'])
        with self.assertRaises(ValueError):
            L.build_identity_body('t', 'not-a-uuid', V['origin'], [], V['nonce'], V['now'])

    def test_signed_vectors_verify_with_server_crypto(self):
        good = V['identity_cases'][0]['doc']
        canon = crypto.canonical_json(good['body']).encode()
        self.assertTrue(crypto.verify_bytes(V['public_key'], canon, good['signature']))
        self.assertEqual(crypto.key_id_for(V['public_key']), V['key_id'])


class Binding(unittest.TestCase):
    def test_shared_vectors(self):
        for c in V['binding_cases']:
            self.assertEqual(L.evaluate_binding(c['config_origin'], c['expected_deployment_id'], c['binding']), c['expect'], c['name'])


class Connections(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(L.classify_ip(None, '1.2.3.4'), 'first'); self.assertEqual(L.classify_ip('1.2.3.4', '1.2.3.4'), 'same')
        self.assertEqual(L.classify_ip('1.2.3.4', '5.6.7.8'), 'changed'); self.assertEqual(L.classify_ip('1.2.3.4', ''), 'none')

    def test_observe_decisions(self):
        row = {'ip': '203.0.113.5', 'last_seen_ts': 1000}
        d = L.observe_decision
        self.assertEqual(d(None, '203.0.113.5', 1000), 'create')
        self.assertEqual(d(row, '203.0.113.5', 1060), 'skip')            # 60 s heartbeat: no write
        self.assertEqual(d(row, '203.0.113.5', 1300), 'touch')           # 5 min: refresh
        self.assertEqual(d(row, '203.0.113.9', 1060), 'rotate')          # address changed
        self.assertEqual(d(row, '203.0.113.5', 1000 + 1801), 'rotate')   # long silence
        self.assertEqual(d(row, '', 1100), 'skip')

    def test_local_ips_only_private_and_bounded(self):
        got = L.sanitize_local_ips(['192.168.1.5', '8.8.8.8', '127.0.0.1', 'fe80::1', '10.0.0.2', '10.0.0.2', 'junk', '172.16.0.1', '192.168.9.9', '10.9.9.9'])
        self.assertEqual(got, ['192.168.1.5', 'fe80::1', '10.0.0.2', '172.16.0.1'])
        self.assertEqual(L.sanitize_local_ips('192.168.1.5'), []); self.assertEqual(L.sanitize_local_ips(None), [])

    def test_public_address_cannot_be_claimed_as_local(self):
        self.assertEqual(L.sanitize_local_ips(['203.0.113.7', '1.1.1.1']), [])


class Egress(unittest.TestCase):
    def test_status(self):
        r = '203.0.113.0/28\n198.51.100.7'
        self.assertEqual(L.egress_status('203.0.113.5', r, 'expected'), 'match')
        self.assertEqual(L.egress_status('198.51.100.7', r, 'expected'), 'match')
        self.assertEqual(L.egress_status('198.51.100.8', r, 'expected'), 'mismatch')
        self.assertEqual(L.egress_status('bogus', r, 'expected'), 'unknown')
        self.assertEqual(L.egress_status('198.51.100.8', r, 'none'), 'na')
        self.assertEqual(L.egress_status('198.51.100.8', '', 'expected'), 'na')

    def test_validation(self):
        self.assertIsNone(L.validate_egress_ranges('203.0.113.10\n198.51.100.0/28')[1])
        for bad in ('10.0.0.0/24', '192.168.1.1', '203.0.113.0/16', '0.0.0.0/0', 'nonsense', '2001:db8::/32'):
            self.assertIsNotNone(L.validate_egress_ranges(bad)[1], bad)


class Diagnostics(unittest.TestCase):
    def test_overall_worst_wins(self):
        self.assertEqual(L.overall([]), 'ok')
        self.assertEqual(L.overall([{'status': 'ok'}, {'status': 'warn'}, {'status': 'info'}]), 'warn')
        self.assertEqual(L.overall([{'status': 'warn'}, {'status': 'fail'}]), 'fail')
        self.assertEqual(L.overall([{'status': 'weird'}]), 'fail')

    def test_proxy_hint(self):
        self.assertEqual(L.proxy_hint(['10.0.0.1'], False), 'info')
        self.assertEqual(L.proxy_hint(['172.18.0.2'] * 5, False), 'fail')
        self.assertEqual(L.proxy_hint(['172.18.0.2'] * 5, True), 'warn')
        self.assertEqual(L.proxy_hint(['203.0.113.1', '198.51.100.2', '203.0.113.9'], False), 'ok')

    def test_client_config_names_expected_deployment(self):
        c = L.client_config(V['origin'], '/sg/api/v1', 'example-company', V['deployment_id'])
        self.assertEqual(c['browser']['deploymentId'], V['deployment_id']); self.assertEqual(c['agent']['deployment_id'], V['deployment_id'])
        self.assertNotIn('serial', json.dumps(c).lower())


class NetworkScenarios(unittest.TestCase):
    """Separate offices / networks / countries, as the server would observe them (documentation addresses)."""
    OFFICES = [(1, '203.0.113.0/24'), (2, '198.51.100.0/24')]            # Dhaka, Singapore
    GATEWAY = '192.0.2.10'                                                 # company VPN gateway (static egress)

    def test_office_suggestion_per_network(self):
        m = L.office_logic.match_office
        self.assertEqual(m('203.0.113.25', self.OFFICES), 1); self.assertEqual(m('198.51.100.9', self.OFFICES), 2)
        self.assertIsNone(m('192.0.2.77', self.OFFICES)); self.assertIsNone(m('192.168.0.5', self.OFFICES))   # LAN address never matches

    def test_roaming_laptop_history(self):
        """Office -> home -> VPN -> office, heartbeats every 60 s."""
        t, rows, now = 0, [], 0
        def beat(ip):
            nonlocal rows
            cur = rows[-1] if rows and rows[-1]['open'] else None
            d = L.observe_decision({'ip': cur['ip'], 'last_seen_ts': cur['last']} if cur else None, ip, now)
            if d == 'rotate':
                cur['open'] = False
            if d in ('create', 'rotate'):
                prev = rows[-1]['ip'] if rows else None
                rows.append({'ip': ip, 'last': now, 'open': True, 'chg': L.classify_ip(prev, ip), 'writes': 1})
            elif d == 'touch':
                cur['last'] = now; cur['writes'] += 1
        for ip, minutes in [('203.0.113.5', 60), ('100.100.100.7', 45), (self.GATEWAY, 30), ('203.0.113.5', 20)]:
            for _ in range(minutes):
                beat(ip); now += 60
            now += 60
        self.assertEqual([r['ip'] for r in rows], ['203.0.113.5', '100.100.100.7', self.GATEWAY, '203.0.113.5'])
        self.assertEqual([r['chg'] for r in rows], ['first', 'changed', 'changed', 'changed'])
        self.assertLessEqual(max(r['writes'] for r in rows), 14)      # 60 heartbeats -> ~12 writes, not 60

    def test_egress_per_office_policy(self):
        self.assertEqual(L.egress_status(self.GATEWAY, self.GATEWAY, 'expected'), 'match')            # on VPN
        self.assertEqual(L.egress_status('100.100.100.7', self.GATEWAY, 'expected'), 'mismatch')      # VPN off at home
        self.assertEqual(L.egress_status('100.100.100.7', '', 'none'), 'na')                          # office without policy

    def test_overnight_silence_closes_row(self):
        row = {'ip': '203.0.113.5', 'last_seen_ts': 0}
        self.assertEqual(L.observe_decision(row, '203.0.113.5', 8 * 3600), 'rotate')                  # same IP next morning = new stretch

    def test_ipv6_and_dual_stack(self):
        self.assertEqual(L.egress_status('2001:db8:1::5', '2001:db8:1::/48', 'expected'), 'match')
        self.assertEqual(L.egress_status('203.0.113.5', '2001:db8:1::/48', 'expected'), 'mismatch')


class NoSpoofing(unittest.TestCase):
    def test_module_has_no_ip_rewriting_features(self):
        text = (ADDONS / 'secure_guard_multisite/models/multisite_logic.py').read_text().lower()
        for word in ('spoof', 'x-forwarded-for', 'socks', 'tunnel('):
            self.assertNotIn(word + '=', text)


if __name__ == '__main__':
    unittest.main()
