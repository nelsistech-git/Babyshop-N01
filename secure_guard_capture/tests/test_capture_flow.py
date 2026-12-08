# -*- coding: utf-8 -*-
"""Odoo integration tests for Phase 08. Run with:
    odoo-bin -d test --test-tags /secure_guard_capture --stop-after-init -i secure_guard_capture
(They need an Odoo 17 installation; the pure rules are covered by test_capture_logic_standalone.py.)"""
import base64
import hashlib
import io
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import new_test_user, tagged

from odoo.addons.secure_guard_monitoring.tests.common import MonitorCommon

from ..models import capture_logic as cl

IP = '203.0.113.9'
REVIEWER = 'base.group_user,secure_guard_capture.group_capture_reviewer'


def make_jpeg(w=320, h=200):
    from PIL import Image
    buf = io.BytesIO()
    img = Image.new('RGB', (w, h), (30, 60, 120))
    for x in range(0, w, 7):
        img.putpixel((x, x % h), (255, 0, x % 255))
    img.save(buf, 'JPEG', quality=60)
    return buf.getvalue()


@tagged('post_install', '-at_install')
class TestCapture(MonitorCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.svc = cls.env['secure.guard.device.service']
        users = dict(company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        cls.reviewer = new_test_user(cls.env, login='cap_reviewer', groups=REVIEWER, **users)
        cls.company.sudo().write({'sg_cap_shot_enabled': True, 'sg_cap_camera_enabled': True,
                                  'sg_cap_shot_min_interval': 60, 'sg_cap_shot_default_interval': 300})

    # ------------------------------------------------------------------ helpers
    def shot_agent(self, label, camera=False):
        dev, act, rec = self.monitored_agent(label, toggles={})
        vals = {'cap_screenshot': True}
        if camera:
            vals['cap_camera'] = True
        rec.with_user(self.owner).write(vals)
        return dev, act, rec

    def upload(self, act, n=1, minutes_ago=3, raw=None, **over):
        raw = raw or make_jpeg()
        body = {'capture_id': 'cap%013d' % n + 'abc', 'captured_at': self.stamp(minutes_ago),
                'trigger': 'scheduled', 'width': 320, 'height': 200,
                'sha256': hashlib.sha256(raw).hexdigest(), 'image_b64': base64.b64encode(raw).decode()}
        body.update(over)
        return self.svc.screenshot(self.company, act, body, IP)

    def poll(self, act):
        return self.svc.camera(self.company, act, {}, IP)

    def request_camera(self, rec, reason='Quarterly equipment check', seconds=120):
        return self.env['secure.guard.camera.session'].with_user(self.owner)._request(rec, reason, seconds)

    def audit(self, rec, event=None):
        dom = [('device_id', '=', rec.id)] + ([('event', '=', event)] if event else [])
        return self.env['secure.guard.capture.audit'].sudo().search(dom, order='id')

    # ------------------------------------------------------------------ permissions
    def test_off_by_default_and_owner_only_to_enable(self):
        _d, act, rec = self.monitored_agent('c-1', toggles={})
        self.assertNotIn('screenshot', rec.sudo()._monitor_enabled_options())
        with self.assertRaises(AccessError):
            rec.with_user(self.dmanager).write({'cap_screenshot': True})
        with self.assertRaises(AccessError):
            rec.with_user(self.dviewer).write({'cap_camera': True})
        rec.with_user(self.owner).write({'cap_screenshot': True})
        rec.with_user(self.dmanager).write({'cap_screenshot': False})        # a manager may reduce
        self.assertFalse(rec.cap_screenshot)
        self.assertEqual(self.audit(rec, 'permission_changed')[:1].actor_name, self.dmanager.name)

    def test_company_switch_overrides_the_device_toggle(self):
        _d, act, rec = self.shot_agent('c-2')
        self.assertIn('screenshot', rec.sudo()._monitor_enabled_options())
        self.company.sudo().sg_cap_shot_enabled = False
        self.addCleanup(self.company.sudo().write, {'sg_cap_shot_enabled': True})
        self.assertNotIn('screenshot', rec.sudo()._monitor_enabled_options())
        err = self.sg_error(lambda: self.upload(act))
        self.assertEqual(err.code, 'sg.capture.not_permitted')

    def test_notice_acknowledgement_is_required(self):
        _d, act, rec = self.monitored_agent('c-3', toggles={}, ack=False)
        rec.with_user(self.owner).write({'cap_screenshot': True})
        self.assertNotIn('screenshot', rec.sudo()._monitor_enabled_options())

    def test_signed_policy_carries_screenshot_options_and_verifies(self):
        _d, act, rec = self.shot_agent('c-4', camera=True)
        rec.with_user(self.owner).write({'cap_screenshot_interval_min': 15})
        doc = self.svc.policy(self.company, act, {}, IP)['policy']
        cats = doc['body']['categories']
        self.assertEqual(cats['screenshot']['interval_seconds'], 900)
        self.assertEqual(cats['camera'], {'enabled': True, 'max_session_seconds': 300})
        from odoo.addons.secure_guard_license.models import crypto
        pub = self.company.sudo().sg_signing_public_key
        self.assertTrue(crypto.verify_bytes(pub, crypto.canonical_json(doc['body']).encode(), doc['signature']))

    def test_policy_version_changes_when_screenshots_are_switched_off(self):
        _d, act, rec = self.shot_agent('c-5')
        v1 = self.svc.policy(self.company, act, {}, IP)['policy']['body']['version']
        rec.with_user(self.owner).write({'cap_screenshot': False})
        p2 = self.svc.policy(self.company, act, {'have_version': v1}, IP)['policy']['body']
        self.assertGreater(p2['version'], v1)
        self.assertFalse(p2['categories']['screenshot']['enabled'])

    # ------------------------------------------------------------------ screenshots
    def test_upload_is_encrypted_and_viewable_only_by_a_reviewer(self):
        _d, act, rec = self.shot_agent('c-6')
        res = self.upload(act)
        self.assertTrue(res['accepted'])
        shot = self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)])
        self.assertEqual(len(shot), 1)
        raw = base64.b64decode(shot.image_enc)
        self.assertTrue(raw.startswith(b'SGS1'))
        self.assertNotIn(b'\xff\xd8\xff', raw[:32])                       # not a JPEG on disk
        self.assertEqual(shot.employee_id, rec.employee_id)
        img, mime = shot.with_user(self.reviewer)._open_image(ip=IP)
        self.assertEqual(img[:3], b'\xff\xd8\xff')
        self.assertEqual(self.audit(rec, 'screenshot_viewed').actor_user_id, self.reviewer)
        for user in (self.owner, self.dmanager, self.dviewer):            # Owner is NOT a reviewer
            with self.assertRaises(AccessError):
                shot.with_user(user)._open_image()
        self.assertEqual(shot.view_count, 1)

    def test_other_tenant_cannot_read(self):
        _d, act, rec = self.shot_agent('c-7')
        self.upload(act)
        shot = self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)])
        other = new_test_user(self.env, login='cap_reviewer2', groups=REVIEWER, company_id=self.company2.id,
                              company_ids=[(6, 0, self.company2.ids)])
        with self.assertRaises(AccessError):
            shot.with_user(other)._open_image()

    def test_rejections_store_nothing(self):
        _d, act, rec = self.shot_agent('c-8')
        raw = make_jpeg()
        for over, code in (({'width': 321}, 'size_mismatch'), ({'sha256': '0' * 64}, 'hash_mismatch'),
                           ({'trigger': 'owner_request'}, 'bad_trigger'), ({'image_b64': 'AAAA'}, 'not_jpeg')):
            err = self.sg_error(lambda o=over: self.upload(act, raw=raw, **o))
            self.assertEqual((err.code, err.details['reason']), ('sg.capture.rejected', code), over)
        self.assertFalse(self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)]))

    def test_duplicate_is_idempotent_and_frequency_is_enforced(self):
        _d, act, rec = self.shot_agent('c-9')
        self.assertFalse(self.upload(act, n=1)['duplicate'])
        self.assertTrue(self.upload(act, n=1)['duplicate'])
        err = self.sg_error(lambda: self.upload(act, n=2))          # a second one right away
        self.assertEqual(err.code, 'sg.capture.too_frequent')
        rec.sudo().cap_last_screenshot_at = fields.Datetime.now() - timedelta(minutes=10)
        self.assertFalse(self.upload(act, n=3)['duplicate'])

    def test_daily_cap(self):
        _d, act, rec = self.shot_agent('c-10')
        self.company.sudo().sg_cap_shot_daily_cap = 1
        self.addCleanup(self.company.sudo().write, {'sg_cap_shot_daily_cap': 200})
        self.upload(act, n=1)
        rec.sudo().cap_last_screenshot_at = fields.Datetime.now() - timedelta(hours=1)
        self.assertEqual(self.sg_error(lambda: self.upload(act, n=2)).code, 'sg.capture.daily_cap')

    def test_pending_or_revoked_computer_cannot_upload(self):
        _d, act, rec = self.shot_agent('c-11')
        rec.with_user(self.owner)._transition('revoke', 'stolen')
        err = self.sg_error(lambda: self.upload(act))
        self.assertEqual(err.code, 'sg.device.not_approved')
        self.assertFalse(self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)]))

    def test_retention_purge_is_audited(self):
        _d, act, rec = self.shot_agent('c-12')
        self.upload(act)
        shot = self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)])
        shot.write({'expires_at': fields.Datetime.now() - timedelta(days=1)})
        self.env['secure.guard.screenshot']._cron_purge()
        self.assertFalse(shot.exists())
        self.assertTrue(self.env['secure.guard.capture.audit'].sudo().search(
            [('company_id', '=', self.company.id), ('event', '=', 'screenshots_purged')]))

    def test_owner_deletes_all_and_it_is_logged(self):
        _d, act, rec = self.shot_agent('c-13')
        self.upload(act)
        rec.with_user(self.owner).action_delete_all_screenshots()
        self.assertFalse(self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)]))
        self.assertTrue(self.audit(rec, 'screenshot_deleted'))

    def test_screenshots_cannot_be_written_or_deleted_by_users(self):
        _d, act, rec = self.shot_agent('c-14')
        self.upload(act)
        shot = self.env['secure.guard.screenshot'].sudo().search([('device_id', '=', rec.id)])
        with self.assertRaises(AccessError):
            shot.with_user(self.owner).write({'expires_at': fields.Datetime.now()})
        with self.assertRaises(AccessError):
            shot.with_user(self.reviewer).unlink()

    # ------------------------------------------------------------------ camera
    def test_camera_request_needs_every_gate(self):
        _d, act, rec = self.monitored_agent('k-1', toggles={})
        with self.assertRaises(UserError):                                  # device not permitted
            self.request_camera(rec)
        self.assertTrue(self.audit(rec, 'camera_blocked'))
        rec.with_user(self.owner).write({'cap_camera': True})
        with self.assertRaises(AccessError):                                # only an owner asks
            self.env['secure.guard.camera.session'].with_user(self.dmanager)._request(rec, 'A proper reason here', 60)
        with self.assertRaises(UserError):
            self.request_camera(rec, reason='no')
        with self.assertRaises(UserError):
            self.request_camera(rec, seconds=99999)
        self.company.sudo().sg_cap_camera_enabled = False
        self.addCleanup(self.company.sudo().write, {'sg_cap_camera_enabled': True})
        with self.assertRaises(UserError):
            self.request_camera(rec)

    def test_full_consented_session_with_audit_trail(self):
        _d, act, rec = self.shot_agent('k-2', camera=True)
        s = self.request_camera(rec, 'Verify the new laptop camera works', 120)
        self.assertEqual((s.state, s.requested_by_id, s.requested_by_name), ('requested', self.owner, self.owner.name))
        out = self.poll(act)
        doc = out['request']['body']
        self.assertEqual((doc['session_id'], doc['requested_by'], doc['device_id']),
                         (s.public_id, self.owner.name, act.install_id))
        self.assertIn('laptop camera', doc['reason'])
        self.assertEqual(s.state, 'offered')
        res = self.svc.camera_respond(self.company, act, {'session_id': s.public_id, 'decision': 'allow',
                                                          'account': 'ACME\\amina'}, IP)
        self.assertEqual(res['state'], 'active')
        self.assertTrue(s.started_at and s.consent_account == 'ACME\\amina')
        self.assertEqual(self.poll(act)['active']['session_id'], s.public_id)
        self.svc.camera_end(self.company, act, {'session_id': s.public_id, 'reason': 'employee'}, IP)
        self.assertEqual((s.state, s.ended_by), ('ended', 'employee'))
        events = self.audit(rec).filtered(lambda a: a.session_id == s).mapped('event')
        self.assertEqual(events, ['camera_requested', 'camera_offered', 'camera_started', 'camera_ended'])
        ok, bad = self.env['secure.guard.capture.audit']._verify_chain_for(self.company)
        self.assertTrue(ok, bad)

    def test_no_consent_no_session(self):
        _d, act, rec = self.shot_agent('k-3', camera=True)
        s = self.request_camera(rec)
        err = self.sg_error(lambda: self.svc.camera_respond(
            self.company, act, {'session_id': s.public_id, 'decision': 'allow'}, IP))   # never offered
        self.assertEqual(err.code, 'sg.camera.not_open')
        self.poll(act)
        self.svc.camera_respond(self.company, act, {'session_id': s.public_id, 'decision': 'decline'}, IP)
        self.assertEqual(s.state, 'declined')
        self.assertFalse(s.started_at)
        self.assertEqual(self.sg_error(lambda: self.svc.camera_respond(
            self.company, act, {'session_id': s.public_id, 'decision': 'allow'}, IP)).code, 'sg.camera.not_open')

    def test_admin_can_end_and_the_computer_learns_it(self):
        _d, act, rec = self.shot_agent('k-4', camera=True)
        s = self.request_camera(rec)
        self.poll(act)
        self.svc.camera_respond(self.company, act, {'session_id': s.public_id, 'decision': 'allow'}, IP)
        s.with_user(self.dmanager).action_end()
        self.assertEqual((s.state, s.ended_by, s.ended_by_user_id), ('ended', 'admin', self.dmanager))
        self.assertIsNone(self.poll(act)['active'])

    def test_expiry_and_overdue_cron(self):
        _d, act, rec = self.shot_agent('k-5', camera=True)
        s = self.request_camera(rec)
        s.sudo().requested_at = fields.Datetime.now() - timedelta(minutes=11)
        self.env['secure.guard.camera.session']._cron_maintain()
        self.assertEqual(s.state, 'expired')
        s2 = self.request_camera(rec, seconds=60)
        self.poll(act)
        self.svc.camera_respond(self.company, act, {'session_id': s2.public_id, 'decision': 'allow'}, IP)
        s2.sudo().started_at = fields.Datetime.now() - timedelta(seconds=200)
        self.env['secure.guard.camera.session']._cron_maintain()
        self.assertEqual((s2.state, s2.ended_by), ('ended', 'timeout'))

    def test_revoking_or_withdrawing_permission_ends_the_session(self):
        _d, act, rec = self.shot_agent('k-6', camera=True)
        s = self.request_camera(rec)
        self.poll(act)
        self.svc.camera_respond(self.company, act, {'session_id': s.public_id, 'decision': 'allow'}, IP)
        rec.with_user(self.owner)._transition('revoke', 'left the company')
        self.assertEqual((s.state, s.ended_by), ('ended', 'revoked'))
        _d2, act2, rec2 = self.shot_agent('k-7', camera=True)
        s2 = self.request_camera(rec2)
        rec2.with_user(self.dmanager).write({'cap_camera': False})
        self.assertEqual(s2.state, 'cancelled')

    def test_one_open_session_and_isolation(self):
        _d, act, rec = self.shot_agent('k-8', camera=True)
        s = self.request_camera(rec)
        with self.assertRaises(UserError):
            self.request_camera(rec)
        _d2, act2, rec2 = self.shot_agent('k-9', camera=True)
        err = self.sg_error(lambda: self.svc.camera_respond(
            self.company, act2, {'session_id': s.public_id, 'decision': 'allow'}, IP))
        self.assertEqual(err.code, 'sg.camera.not_found')               # another computer's session id
        self.assertEqual(self.sg_error(lambda: self.svc.camera_end(
            self.company, act, {'session_id': s.public_id, 'reason': 'admin'}, IP)).code, 'sg.request.invalid')

    def test_sessions_and_audit_are_immutable(self):
        _d, act, rec = self.shot_agent('k-10', camera=True)
        s = self.request_camera(rec)
        with self.assertRaises(AccessError):
            s.with_user(self.owner).write({'state': 'active'})
        with self.assertRaises(UserError):
            s.sudo().unlink()
        a = self.audit(rec, 'camera_requested')
        with self.assertRaises(AccessError):
            a.sudo().write({'note': 'x'})
        self.env.cr.execute('UPDATE secure_guard_capture_audit SET note = %s WHERE id = %s', ['tampered', a.id])
        a.invalidate_recordset()
        ok, bad = self.env['secure.guard.capture.audit']._verify_chain_for(self.company)
        self.assertFalse(ok)
        self.assertEqual(bad, a.id)
