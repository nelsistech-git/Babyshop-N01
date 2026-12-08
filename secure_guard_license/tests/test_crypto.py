# -*- coding: utf-8 -*-
import json
import os
import shutil
import subprocess
import time
import unittest

from odoo.tests.common import BaseCase, tagged

from ..models import crypto

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
VERIFIER = os.path.join(ROOT, 'browser', 'src', 'security', 'lease-verifier.js')


@tagged('post_install', '-at_install')
class TestCrypto(BaseCase):

    def test_serial_format_and_uniqueness(self):
        serials = {crypto.generate_serial() for _i in range(2000)}
        self.assertEqual(len(serials), 2000)
        for s in list(serials)[:50]:
            groups = s.split('-')
            self.assertEqual(len(groups), 8)
            self.assertTrue(all(len(g) == 4 for g in groups))
            self.assertTrue(set(s.replace('-', '')) <= set(crypto.SERIAL_ALPHABET))
            self.assertEqual(crypto.normalize_serial(s), s)

    def test_normalize_serial(self):
        s = crypto.generate_serial()
        self.assertEqual(crypto.normalize_serial(' ' + s.lower() + ' '), s)
        self.assertEqual(crypto.normalize_serial(s.replace('-', '')), s)
        for bad in (None, '', 'x', s[:-1], s + 'A', '!' * 32, 'A' * 80, 123):
            self.assertIsNone(crypto.normalize_serial(bad))

    def test_hash_is_keyed_and_domain_separated(self):
        s = crypto.generate_serial()
        self.assertNotEqual(crypto.hash_serial(b'k1' * 16, s), crypto.hash_serial(b'k2' * 16, s))
        self.assertNotEqual(crypto.hash_serial(b'k1' * 16, s), crypto.hash_fingerprint(b'k1' * 16, s))
        self.assertEqual(len(crypto.hash_serial(b'k' * 32, s)), 64)

    def test_mask_never_reveals_middle(self):
        s = crypto.generate_serial()
        masked = crypto.mask_serial(s)
        for g in s.split('-')[1:-1]:
            self.assertNotIn(g, masked.split('-')[1:-1])

    def test_secret_loading_fails_closed(self):
        with self.assertRaises(crypto.KeyConfigError):
            crypto.load_secret('NOPE', environ={})
        with self.assertRaises(crypto.KeyConfigError):
            crypto.load_secret('K', environ={'K': 'short'})
        self.assertEqual(crypto.load_secret('K', environ={'K': 'x' * 20}), 'x' * 20)

    def test_seal_roundtrip_and_tamper(self):
        key = crypto.derive_key('s' * 20, 'a')
        blob = crypto.seal(key, b'secret', b'aad')
        self.assertEqual(crypto.unseal(key, blob, b'aad'), b'secret')
        with self.assertRaises(crypto.KeyConfigError):
            crypto.unseal(key, blob, b'other-aad')
        with self.assertRaises(crypto.KeyConfigError):
            crypto.unseal(crypto.derive_key('s' * 20, 'b'), blob, b'aad')
        with self.assertRaises(crypto.KeyConfigError):
            crypto.unseal(key, blob[:-4] + 'AAAA', b'aad')
        self.assertNotEqual(crypto.seal(key, b'secret', b'aad'), blob)  # random nonce

    def test_canonical_json(self):
        self.assertEqual(crypto.canonical_json({'b': 1, 'a': {'d': 'é', 'c': [2, 1]}}),
                         '{"a":{"c":[2,1],"d":"é"},"b":1}')
        with self.assertRaises(ValueError):
            crypto.canonical_json({'x': float('nan')})

    def test_lease_signature_and_tamper(self):
        priv, pub = crypto.generate_keypair()
        body = {'tenant': 't', 'version': 1}
        lease = crypto.sign_lease(priv, crypto.key_id_for(pub), body)
        data = crypto.canonical_json(lease['body']).encode()
        self.assertTrue(crypto.verify_bytes(pub, data, lease['signature']))
        self.assertFalse(crypto.verify_bytes(pub, data.replace(b'1', b'2'), lease['signature']))
        self.assertFalse(crypto.verify_bytes(crypto.generate_keypair()[1], data, lease['signature']))

    def test_parse_public_key_strict(self):
        _priv, pub = crypto.generate_keypair()
        self.assertIsNotNone(crypto.parse_public_key(pub))
        for bad in (None, '', 'not base64!', 'AAAA', pub[:-4], 'A' * 500):
            self.assertIsNone(crypto.parse_public_key(bad))

    def test_token_lifecycle_and_domain_separation(self):
        priv, pub = crypto.generate_keypair()
        now = int(time.time())
        tok = crypto.make_token(priv, {'typ': 'device', 'did': 'x', 'exp': now + 60})
        self.assertEqual(crypto.parse_token(tok, pub, now)['did'], 'x')
        self.assertIsNone(crypto.parse_token(tok, pub, now + 61))            # expired
        self.assertIsNone(crypto.parse_token(tok, crypto.generate_keypair()[1], now))  # other key
        p, b, s = tok.split('.')
        self.assertIsNone(crypto.parse_token('.'.join((p, b[:-2] + 'xx', s)), pub, now))  # tampered
        self.assertIsNone(crypto.parse_token('junk', pub, now))
        # A token signature must never validate as a lease signature over the same bytes.
        self.assertFalse(crypto.verify_bytes(pub, base64_dec(b), s_std(s)))
        wrong_type = crypto.make_token(priv, {'typ': 'lease', 'exp': now + 60})
        self.assertIsNone(crypto.parse_token(wrong_type, pub, now))

    @unittest.skipUnless(shutil.which('node') and os.path.exists(VERIFIER),
                         'node or the Phase 02 browser sources are not available')
    def test_python_lease_verifies_in_phase02_browser_code(self):
        """The real browser verifier (Phase 02) must accept our signature and reject tampering."""
        priv, pub = crypto.generate_keypair()
        body = {'tenant': 'acme', 'device_id': 'a' * 32, 'product': 'browser',
                'license_type': 'annual', 'issued_at': '2026-01-01T00:00:00Z',
                'valid_until': '2027-01-01T23:59:59Z', 'grace_until': '2027-01-15T23:59:59Z',
                'version': 3}
        lease = crypto.sign_lease(priv, crypto.key_id_for(pub), body)
        script = (
            "const {verifyLease}=require(%r);const i=JSON.parse(require('fs').readFileSync(0,'utf8'));"
            "const ctx={publicKeyB64:i.pub,keyId:i.lease.key_id,tenant:'acme',deviceId:'a'.repeat(32),"
            "product:'browser',now:Date.parse('2026-06-01T00:00:00Z')};"
            "const ok=verifyLease(i.lease,ctx);const v=ok.body&&ok.body.version;i.lease.body.version=4;const bad=verifyLease(i.lease,ctx);"
            "console.log(JSON.stringify({ok:{ok:ok.ok,version:v},bad}));" % VERIFIER)
        out = subprocess.run(['node', '-e', script], input=json.dumps({'pub': pub, 'lease': lease}),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        res = json.loads(out.stdout)
        self.assertTrue(res['ok']['ok'], res)
        self.assertEqual(res['ok']['version'], 3)
        self.assertEqual(res['bad'], {'ok': False, 'reason': 'bad_signature'})


def base64_dec(b64url):
    import base64
    return base64.b64decode(b64url + '=' * (-len(b64url) % 4), altchars=b'-_')


def s_std(b64url):
    import base64
    return base64.b64encode(base64.urlsafe_b64decode(b64url + '=' * (-len(b64url) % 4))).decode()
