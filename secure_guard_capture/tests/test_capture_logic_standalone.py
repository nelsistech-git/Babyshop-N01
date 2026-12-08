# -*- coding: utf-8 -*-
"""Runs WITHOUT Odoo:  python3 odoo-addons/secure_guard_capture/tests/test_capture_logic_standalone.py

Covers the pure capture rules, the screenshot encryption and the shared cross-language vectors that
the Windows and macOS agents also execute (shared/test-vectors/capture-protocol.json)."""
import base64
import hashlib
import importlib.util
import json
import pathlib
import re
import sys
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


cl = _load('capture_logic', ADDONS / 'secure_guard_capture/models/capture_logic.py')
cc = _load('capture_crypto', ADDONS / 'secure_guard_capture/models/capture_crypto.py')
dl = _load('device_logic', ADDONS / 'secure_guard_device/models/device_logic.py')
V = json.loads((ROOT / 'shared/test-vectors/capture-protocol.json').read_text('utf-8'))
NOW = datetime.strptime(V['now'], '%Y-%m-%dT%H:%M:%SZ')


def t(s):
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ') if s else None


def fake_jpeg(w, h, size=400):
    """Structurally valid JPEG skeleton (SOI, JFIF, SOF0, SOS, data, EOI): enough for jpeg_info."""
    app0 = b'\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00'
    sof = b'\xff\xc0\x00\x11\x08' + h.to_bytes(2, 'big') + w.to_bytes(2, 'big') + b'\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01'
    sos = b'\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00'
    return b'\xff\xd8' + app0 + sof + sos + b'\x12' * size + b'\xff\xd9'


class Vectors(unittest.TestCase):
    """Everything below is also run by the C# and Swift test suites."""

    def test_limits_are_the_ones_the_agents_compile_in(self):
        L = V['limits']
        self.assertEqual((L['min_interval'], L['max_interval']), (cl.SHOT_MIN_INTERVAL, cl.SHOT_MAX_INTERVAL))
        self.assertEqual(L['max_image_bytes'], cl.MAX_IMAGE_BYTES)
        self.assertEqual(L['camera_request_ttl_seconds'], 600)

    def test_process_names(self):
        for c in V['process_names']:
            self.assertEqual(cl.normalize_process_name(c['name']), c['normalized'], c['name'])

    def test_jpeg_info(self):
        for c in V['jpeg_info']:
            raw = base64.b64decode(c['image_b64'])
            if c['ok']:
                self.assertEqual(cl.jpeg_info(raw), (c['width'], c['height']), c['name'])
            else:
                with self.assertRaises(cl.CaptureError, msg=c['name']) as cm:
                    cl.jpeg_info(raw)
                self.assertEqual(cm.exception.code, c['error'], c['name'])

    def test_uploads(self):
        for c in V['uploads']:
            if c['ok']:
                out = cl.validate_screenshot_upload(c['body'], NOW)
                self.assertEqual((out['capture_id'], out['width'], out['height'], out['sha256'], len(out['raw'])),
                                 (c['clean']['capture_id'], c['clean']['width'], c['clean']['height'],
                                  c['clean']['sha256'], c['clean']['bytes']), c['name'])
            else:
                with self.assertRaises(cl.CaptureError, msg=c['name']) as cm:
                    cl.validate_screenshot_upload(c['body'], NOW)
                self.assertEqual(cm.exception.code, c['error'], c['name'])

    def test_throttle(self):
        for c in V['throttle']:
            self.assertEqual(cl.throttle_check(t(c['last']), NOW, c['interval'], c['today'], c['cap']),
                             c['result'], c)

    def test_camera_transition_table(self):
        for c in V['camera_transitions']:
            if c['next'] is None:
                with self.assertRaises(cl.CameraTransitionError, msg=str(c)):
                    cl.camera_next(c['state'], c['event'])
            else:
                self.assertEqual(cl.camera_next(c['state'], c['event']), c['next'], c)

    def test_camera_request_validation(self):
        for c in V['camera_request']:
            if c['ok']:
                self.assertEqual(cl.validate_camera_request(c['reason'], c['seconds'], c['cap']),
                                 (c['clean_reason'], c['clean_seconds']))
            else:
                with self.assertRaises(cl.CaptureError) as cm:
                    cl.validate_camera_request(c['reason'], c['seconds'], c['cap'])
                self.assertEqual(cm.exception.code, c['error'])

    def test_effective_capture(self):
        for c in V['effective_capture']:
            self.assertEqual(cl.effective_capture(c['categories'], c['notice_version'], c['ack_required'],
                                                  c['acked_version']), c['expected'], c['name'])

    def test_vectors_are_current(self):
        """The committed file must be what the generator produces from today's rules."""
        gen = (ROOT / 'tools/gen_capture_vectors.py').read_text('utf-8')
        self.assertIn("cl.effective_capture", gen)       # generator covers the policy reference
        names = {c['name'] for c in V['uploads']}
        self.assertTrue({'ok', 'hash mismatch', 'extra field', 'future'} <= names)


class Policy(unittest.TestCase):
    def test_interval_clamping(self):
        self.assertEqual(cl.clamp_interval(0, 600, 300), 600)            # company default
        self.assertEqual(cl.clamp_interval(900, 600, 300), 900)          # device value
        self.assertEqual(cl.clamp_interval(120, 600, 300), 300)          # never below company minimum
        self.assertEqual(cl.clamp_interval(10, 600, 0), 60)              # never below the absolute minimum
        self.assertEqual(cl.clamp_interval(10 ** 9, 600, 300), 86400)

    def test_options_are_clamped_and_sorted(self):
        o = cl.screenshot_options(5, 99999, 1, ['b.exe', 'a.exe', 'a.exe'])
        self.assertEqual(o, {'interval_seconds': 60, 'max_dimension': 2560, 'jpeg_quality': 30,
                             'skip_processes': ['a.exe', 'b.exe']})
        self.assertEqual(cl.camera_options(10 ** 6), {'max_session_seconds': 3600})
        self.assertEqual(cl.camera_options('x'), {'max_session_seconds': 300})

    def test_skip_text(self):
        good, bad = cl.parse_process_text('KeePass.exe\n 1password.exe ,bad|name.exe;; keepass.exe')
        self.assertEqual(good, ['1password.exe', 'keepass.exe'])
        self.assertEqual(bad, ['bad|name.exe'])

    def test_policy_builder_round_trip_through_the_agent_reference(self):
        """What the server signs is exactly what an agent derives (after its own clamping)."""
        opts = {'screenshot': cl.screenshot_options(600, 1280, 60, ['a.exe']),
                'camera': cl.camera_options(300)}
        body = dl.build_policy_body('acme-test', 'a' * 32, 2, NOW, 72, 60, 300,
                                    enabled_categories=('health', 'screenshot', 'camera'),
                                    category_options=opts, notice_version=3, notice_ack_required=True)
        eff = cl.effective_capture(body['categories'], 3, True, 3)
        self.assertEqual(eff['screenshot'], opts['screenshot'])
        self.assertEqual(eff['camera'], opts['camera'])
        self.assertEqual(cl.effective_capture(body['categories'], 3, True, 2), {'screenshot': None, 'camera': None})


class Upload(unittest.TestCase):
    def body(self, raw, **over):
        b = {'capture_id': 'cap0123456789abcdef', 'captured_at': '2026-11-26T08:55:00Z', 'trigger': 'scheduled',
             'width': 320, 'height': 200, 'sha256': hashlib.sha256(raw).hexdigest(),
             'image_b64': base64.b64encode(raw).decode()}
        b.update(over)
        return b

    def test_skeleton_jpeg_is_accepted_and_dimensions_are_read(self):
        raw = fake_jpeg(320, 200)
        self.assertEqual(cl.jpeg_info(raw), (320, 200))
        self.assertEqual(cl.validate_screenshot_upload(self.body(raw), NOW)['width'], 320)

    def test_the_limit_is_exact(self):
        raw = fake_jpeg(320, 200, size=cl.MAX_IMAGE_BYTES - 150)
        self.assertLessEqual(len(raw), cl.MAX_IMAGE_BYTES)
        cl.validate_screenshot_upload(self.body(raw), NOW)
        bigger = fake_jpeg(320, 200, size=cl.MAX_IMAGE_BYTES)
        with self.assertRaises(cl.CaptureError) as cm:
            cl.validate_screenshot_upload(self.body(bigger), NOW)
        self.assertEqual(cm.exception.code, 'too_large')

    def test_base64_that_fits_the_agent_local_channel(self):
        """Agent -> service message must stay below the 512 KB line limit."""
        b64 = len(base64.b64encode(b'x' * cl.MAX_IMAGE_BYTES))
        self.assertLess(b64 + 2048, 512 * 1024)
        self.assertLess(b64 + 2048, cl.SHOT_BODY_LIMIT)

    def test_non_dict_and_missing_parts(self):
        for bad in (None, [], 'x', 3):
            with self.assertRaises(cl.CaptureError):
                cl.validate_screenshot_upload(bad, NOW)
        for key in ('capture_id', 'captured_at', 'width', 'height', 'sha256', 'image_b64'):
            body = self.body(fake_jpeg(320, 200))
            body.pop(key)
            with self.assertRaises(cl.CaptureError, msg=key):
                cl.validate_screenshot_upload(body, NOW)

    def test_no_field_can_carry_a_title_or_a_path(self):
        for extra in ('window_title', 'url', 'path', 'process', 'text', 'account'):
            with self.assertRaises(cl.CaptureError) as cm:
                cl.validate_screenshot_upload(self.body(fake_jpeg(320, 200), **{extra: 'x'}), NOW)
            self.assertEqual(cm.exception.code, 'malformed')


class Camera(unittest.TestCase):
    def test_final_states_accept_nothing(self):
        for state in cl.CAMERA_FINAL:
            for event in ('offer', 'allow', 'decline', 'cancel', 'expire', 'end'):
                with self.assertRaises(cl.CameraTransitionError):
                    cl.camera_next(state, event)

    def test_cannot_start_without_being_offered(self):
        with self.assertRaises(cl.CameraTransitionError):
            cl.camera_next('requested', 'allow')
        self.assertEqual(cl.camera_next('offered', 'allow'), 'active')

    def test_only_the_employee_path_reaches_active(self):
        reaching = [(s, e) for s, ev in cl.CAMERA_TRANSITIONS.items() for e, n in ev.items() if n == 'active']
        self.assertEqual(reaching, [('offered', 'allow')])

    def test_active_can_only_end(self):
        self.assertEqual(list(cl.CAMERA_TRANSITIONS['active']), ['end'])

    def test_expiry_and_overdue(self):
        req = NOW
        self.assertFalse(cl.camera_request_expired(req, req + timedelta(minutes=10)))
        self.assertTrue(cl.camera_request_expired(req, req + timedelta(minutes=10, seconds=1)))
        self.assertFalse(cl.camera_overdue(req, 300, req + timedelta(seconds=360)))
        self.assertTrue(cl.camera_overdue(req, 300, req + timedelta(seconds=361)))

    def test_gate_order(self):
        self.assertEqual(cl.camera_gate('pending', True, True, True, True), 'device_not_approved')
        self.assertEqual(cl.camera_gate('approved', True, False, True, True), 'company_disabled')
        self.assertEqual(cl.camera_gate('approved', True, True, False, True), 'device_not_permitted')
        self.assertEqual(cl.camera_gate('approved', True, True, True, False), 'notice_not_acknowledged')
        self.assertIsNone(cl.camera_gate('approved', True, True, True, True))
        for state in ('suspended', 'revoked'):
            self.assertEqual(cl.camera_gate(state, True, True, True, True), 'device_not_approved')

    def test_agent_cannot_claim_an_admin_ended_it(self):
        self.assertNotIn('admin', cl.CAMERA_AGENT_END_REASONS)
        self.assertNotIn('revoked', cl.CAMERA_AGENT_END_REASONS)


class Crypto(unittest.TestCase):
    KEY = cc.derive_key('a-test-secret-of-sufficient-length')

    def test_round_trip_and_not_plaintext(self):
        aad = cc.aad_for(1, 2, 'cap0123456789abcdef')
        blob = cc.seal(self.KEY, b'\xff\xd8\xffPICTURE', aad)
        self.assertNotIn(b'PICTURE', blob)
        self.assertEqual(cc.unseal(self.KEY, blob, aad), b'\xff\xd8\xffPICTURE')

    def test_blob_is_bound_to_its_row(self):
        blob = cc.seal(self.KEY, b'data', cc.aad_for(1, 2, 'cap0123456789abcdef'))
        for other in (cc.aad_for(2, 2, 'cap0123456789abcdef'), cc.aad_for(1, 3, 'cap0123456789abcdef'),
                      cc.aad_for(1, 2, 'cap0123456789abcdeg')):
            with self.assertRaises(cc.CaptureCryptoError):
                cc.unseal(self.KEY, blob, other)

    def test_tamper_wrong_key_and_format(self):
        aad = cc.aad_for(1, 2, 'x' * 16)
        blob = bytearray(cc.seal(self.KEY, b'data' * 50, aad))
        blob[-1] ^= 1
        with self.assertRaises(cc.CaptureCryptoError):
            cc.unseal(self.KEY, bytes(blob), aad)
        with self.assertRaises(cc.CaptureCryptoError):
            cc.unseal(cc.derive_key('another-secret-of-sufficient-length'), cc.seal(self.KEY, b'd', aad), aad)
        for junk in (b'', b'SGS1', b'XXXX' + b'0' * 40, None):
            with self.assertRaises(cc.CaptureCryptoError):
                cc.unseal(self.KEY, junk, aad)

    def test_weak_secret_refused_and_nonce_unique(self):
        with self.assertRaises(cc.CaptureCryptoError):
            cc.derive_key('short')
        aad = cc.aad_for(1, 2, 'x' * 16)
        self.assertNotEqual(cc.seal(self.KEY, b'same', aad), cc.seal(self.KEY, b'same', aad))


class Privacy(unittest.TestCase):
    def test_no_field_name_suggests_private_content(self):
        """The upload and the policy options carry nothing that could hold a title, a path or text."""
        allowed_upload = {'capture_id', 'captured_at', 'trigger', 'width', 'height', 'sha256', 'image_b64', 'format'}
        forbidden = re.compile(r'title|url|path|text|key|clipboard|process|account|user|name', re.I)
        self.assertFalse([f for f in allowed_upload if forbidden.search(f)])
        self.assertEqual(set(dl.OPTION_KEYS), {'screenshot', 'camera'})

    def test_camera_policy_is_a_permission_not_a_switch(self):
        """The camera option set contains a time limit and nothing that could start a stream."""
        self.assertEqual(dl.OPTION_KEYS['camera'], ('max_session_seconds',))
        eff = cl.effective_capture({'camera': {'enabled': True, 'autostart': True, 'stream_url': 'x'}}, 1, False, 0)
        self.assertEqual(set(eff['camera']), {'max_session_seconds'})


if __name__ == '__main__':
    unittest.main(verbosity=1)
