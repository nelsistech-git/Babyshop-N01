# -*- coding: utf-8 -*-
"""Pure-Python tests (no database). They also run without Odoo installed:

    python3 odoo-addons/secure_guard_browser/tests/test_primitives.py
"""
import importlib.util
import os
import unittest

try:
    from ..models import auth_primitives as P
except ImportError:      # executed standalone, outside an Odoo addon package
    _path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'models',
                         'auth_primitives.py')
    _spec = importlib.util.spec_from_file_location('sg_auth_primitives', _path)
    P = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(P)

try:
    from odoo.tests.common import BaseCase as _Base, tagged
except ImportError:
    _Base = unittest.TestCase

    def tagged(*_tags):
        return lambda cls: cls

RFC_SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'    # base32 of the RFC 6238 key "12345678901234567890"


@tagged('post_install', '-at_install')
class TestLoginNormalisation(_Base):

    def test_valid(self):
        self.assertEqual(P.normalize_login('  Rahim.Uddin  '), 'rahim.uddin')
        self.assertEqual(P.normalize_login('a1'), None)              # too short (min 3)
        self.assertEqual(P.normalize_login('emp-001'), 'emp-001')
        self.assertEqual(P.normalize_login('rahim@acme.example'), 'rahim@acme.example')

    def test_invalid(self):
        for bad in (None, 42, '', ' ', 'ab', '-abc', 'abc-', 'a b c', 'a' * 65, 'x;drop',
                    'user\nname', "o'brien", '<script>', '../etc'):
            self.assertIsNone(P.normalize_login(bad), repr(bad))


@tagged('post_install', '-at_install')
class TestPasswordHashing(_Base):

    def test_roundtrip_and_salting(self):
        h1 = P.hash_password('Correct-Horse-9', force_scrypt=True)
        h2 = P.hash_password('Correct-Horse-9', force_scrypt=True)
        self.assertNotEqual(h1, h2)                                  # unique salt
        self.assertTrue(h1.startswith('$scrypt$'))
        self.assertTrue(P.verify_password(h1, 'Correct-Horse-9'))
        self.assertFalse(P.verify_password(h1, 'Correct-Horse-8'))
        self.assertNotIn('Correct-Horse', h1)                        # plaintext is nowhere

    def test_backend_default_roundtrip(self):
        h = P.hash_password('Another-Pass-42')
        self.assertTrue(P.verify_password(h, 'Another-Pass-42'))
        self.assertFalse(P.verify_password(h, 'another-pass-42'))

    @unittest.skipUnless(P._ARGON2, 'argon2-cffi not installed in this environment')
    def test_argon2id_default(self):
        h = P.hash_password('Another-Pass-42')
        self.assertTrue(h.startswith('$argon2id$'))
        self.assertFalse(P.needs_rehash(h))
        self.assertTrue(P.needs_rehash(P.hash_password('Another-Pass-42', force_scrypt=True)))

    def test_unicode_normalisation(self):
        composed, decomposed = 'Caf\u00e9-Pass-77', 'Cafe\u0301-Pass-77'
        self.assertTrue(P.verify_password(P.hash_password(composed, True), decomposed))

    def test_malformed_and_hostile_inputs_are_false(self):
        h = P.hash_password('Valid-Pass-123', force_scrypt=True)
        for stored in ('', 'plain', '$scrypt$', '$scrypt$n=1,r=1,p=1$AA$AA', None, 5,
                       '$scrypt$n=99999999,r=8,p=1$AAAA$AAAA', '$unknown$x$y'):
            self.assertFalse(P.verify_password(stored, 'Valid-Pass-123'), repr(stored))
        for pw in ('', None, 123, 'x' * (P.MAX_VERIFY_LEN + 1)):
            self.assertFalse(P.verify_password(h, pw), repr(pw)[:20])

    def test_hash_requires_password(self):
        with self.assertRaises(ValueError):
            P.hash_password('')

    def test_dummy_verify_is_false_and_cheap_to_call(self):
        self.assertFalse(P.dummy_verify('whatever'))
        self.assertFalse(P.dummy_verify(''))


@tagged('post_install', '-at_install')
class TestPolicy(_Base):

    def ok(self, pw, **kw):
        self.assertEqual(P.validate_password(pw, **kw), [], pw)

    def test_accepts_good_password(self):
        self.ok('Tr4ining-Day-Blue')

    def test_length_and_classes(self):
        self.assertTrue(P.validate_password('Short1a'))
        self.assertTrue(P.validate_password('alllowercase1234'))
        self.assertTrue(P.validate_password('ALLUPPERCASE1234'))
        self.assertTrue(P.validate_password('NoDigitsHereAtAll'))
        self.assertTrue(P.validate_password('Tr4ining-Day-Blue', require_symbol=False,
                                            min_length=30))
        self.assertTrue(P.validate_password('Tr4iningDayBlue', require_symbol=True))
        self.ok('Tr4ining!DayBlue', require_symbol=True)

    def test_max_length(self):
        self.assertTrue(P.validate_password('Aa1' + 'x' * 200))

    def test_common_and_trivial(self):
        self.assertTrue(P.validate_password('Password123', min_length=8))
        self.assertTrue(P.validate_password('aaaaaaaaaaaA1', min_length=8))

    def test_forbidden_substrings(self):
        self.assertTrue(P.validate_password('Rahim.Uddin-2026X', forbid=['rahim.uddin', 'Rahim']))
        self.ok('Tr4ining-Day-Blue', forbid=['ab', 'rahim'])             # short items ignored

    def test_whitespace_edges_and_non_string(self):
        self.assertTrue(P.validate_password(' Tr4ining-Day-Blue'))
        self.assertTrue(P.validate_password(None))

    def test_temp_password(self):
        seen = set()
        for _ in range(200):
            pw = P.generate_temp_password(16)
            seen.add(pw)
            self.assertEqual(len(pw), 16)
            self.assertEqual(P.validate_password(pw, min_length=12, require_symbol=True), [])
            self.assertFalse(set(pw) & set('0O1lI'))
        self.assertEqual(len(seen), 200)                              # no repeats
        self.assertEqual(len(P.generate_temp_password(4)), 12)        # floor
        self.assertEqual(len(P.generate_temp_password(500)), 64)      # ceiling
        self.assertTrue(P.validate_password(P.generate_temp_password(16, False),
                                            require_symbol=True))


@tagged('post_install', '-at_install')
class TestTokens(_Base):

    def test_format_and_uniqueness(self):
        a, b = P.new_token(P.ACCESS_PREFIX), P.new_token(P.ACCESS_PREFIX)
        self.assertNotEqual(a, b)
        self.assertTrue(P.token_well_formed(a, P.ACCESS_PREFIX))
        self.assertFalse(P.token_well_formed(a, P.REFRESH_PREFIX))   # types never interchange
        for bad in (None, '', 'sgu1a_short', a + 'x', a[:-1], a.replace('sgu1a_', 'sgu1r_'),
                    'sgt1.aaa.bbb', 5):
            self.assertFalse(P.token_well_formed(bad, P.ACCESS_PREFIX), repr(bad))

    def test_keyed_hash(self):
        t = P.new_token(P.REFRESH_PREFIX)
        self.assertEqual(P.hash_token(b'k' * 32, t), P.hash_token(b'k' * 32, t))
        self.assertNotEqual(P.hash_token(b'k' * 32, t), P.hash_token(b'j' * 32, t))
        self.assertNotIn(t, P.hash_token(b'k' * 32, t))
        self.assertEqual(len(P.hash_token(b'k' * 32, t)), 64)


@tagged('post_install', '-at_install')
class TestTotp(_Base):

    def test_rfc6238_vectors(self):
        # RFC 6238 appendix B (SHA-1); the RFC lists 8 digits, we use the last 6.
        for ts, code in ((59, '287082'), (1111111109, '081804'), (1111111111, '050471'),
                         (1234567890, '005924'), (2000000000, '279037'),
                         (20000000000, '353130')):
            self.assertEqual(P.totp_code(RFC_SECRET, ts // 30), code, ts)

    def test_verify_window_and_drift(self):
        now = 1111111109
        step = now // 30
        self.assertEqual(P.verify_totp(RFC_SECRET, P.totp_code(RFC_SECRET, step), now), step)
        self.assertEqual(P.verify_totp(RFC_SECRET, P.totp_code(RFC_SECRET, step - 1), now),
                         step - 1)
        self.assertEqual(P.verify_totp(RFC_SECRET, P.totp_code(RFC_SECRET, step + 1), now),
                         step + 1)
        self.assertIsNone(P.verify_totp(RFC_SECRET, P.totp_code(RFC_SECRET, step + 2), now))
        self.assertIsNone(P.verify_totp(RFC_SECRET, P.totp_code(RFC_SECRET, step - 2), now))

    def test_replay_is_rejected(self):
        now = 1111111109
        step = now // 30
        code = P.totp_code(RFC_SECRET, step)
        self.assertEqual(P.verify_totp(RFC_SECRET, code, now, last_step=step - 1), step)
        self.assertIsNone(P.verify_totp(RFC_SECRET, code, now, last_step=step))
        # An older code than the last accepted one is also refused.
        self.assertIsNone(P.verify_totp(RFC_SECRET, P.totp_code(RFC_SECRET, step - 1), now,
                                        last_step=step))

    def test_malformed_codes(self):
        for bad in (None, '', '12345', '1234567', 'abcdef', '12 456', 123456, '٣٣٣٣٣٣'):
            self.assertIsNone(P.verify_totp(RFC_SECRET, bad, 1111111109), repr(bad))

    def test_secret_and_uri(self):
        s = P.new_totp_secret()
        self.assertEqual(len(s), 32)
        self.assertNotEqual(s, P.new_totp_secret())
        self.assertTrue(P.verify_totp(s, P.totp_code(s, 1000), 1000 * 30 + 5))
        uri = P.provisioning_uri(s, 'rahim@acme', 'Secure Browser')
        self.assertTrue(uri.startswith('otpauth://totp/Secure%20Browser:rahim%40acme?secret='))
        self.assertIn('&digits=6&period=30', uri)


if __name__ == '__main__':
    unittest.main()
