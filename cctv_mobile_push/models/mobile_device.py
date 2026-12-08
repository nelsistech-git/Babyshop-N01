# -*- coding: utf-8 -*-
import base64
import json
import logging
import time

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from odoo import api, fields, models

_logger = logging.getLogger(__name__)
_TOKEN_CACHE = {}   # service-account email -> (access_token, expiry)
_SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=')


class CctvMobileDevice(models.Model):
    """One row per phone that signed in to the mobile app.

    System parameter `cctv_mobile_push.service_account_json` must hold the Firebase
    service-account key (Firebase console > Project settings > Service accounts).
    """
    _name = 'cctv.mobile.device'
    _description = 'CCTV Mobile Device'
    _order = 'last_seen desc'

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    token = fields.Char(required=True, index=True)
    platform = fields.Selection([('android', 'Android'), ('ios', 'iOS')], default='android')
    last_seen = fields.Datetime(default=fields.Datetime.now)

    _sql_constraints = [('token_uniq', 'unique(token)', 'This device token is already registered.')]

    # ---- called by the app with the user's own session (call_kw) ----
    @api.model
    def register_token(self, token, platform='android'):
        if not token:
            return False
        rec = self.sudo().search([('token', '=', token)], limit=1)
        vals = {'user_id': self.env.uid, 'platform': platform if platform in ('android', 'ios') else 'android',
                'last_seen': fields.Datetime.now()}
        if rec:
            rec.write(vals)
        else:
            self.sudo().create(dict(vals, token=token))
        return True

    @api.model
    def unregister_token(self, token):
        self.sudo().search([('token', '=', token), ('user_id', '=', self.env.uid)]).unlink()
        return True

    @api.model
    def send_test(self):
        devs = self.sudo().search([('user_id', '=', self.env.uid)])
        if not devs:
            return {'sent': 0, 'note': 'No device registered for this user'}
        sent = sum(1 for d in devs if d._send('CCTV test', 'Push notifications are working.', {'type': 'test'}))
        return {'sent': sent}

    # ---- sending ----
    def _access_token(self, info):
        email = info['client_email']
        cached = _TOKEN_CACHE.get(email)
        if cached and cached[1] > time.time() + 60:
            return cached[0]
        now = int(time.time())
        head = _b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())
        claim = _b64(json.dumps({'iss': email, 'scope': _SCOPE, 'aud': 'https://oauth2.googleapis.com/token',
                                 'iat': now, 'exp': now + 3600}).encode())
        signing_input = head + b'.' + claim
        key = serialization.load_pem_private_key(info['private_key'].encode(), password=None)
        sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        assertion = (signing_input + b'.' + _b64(sig)).decode()
        r = requests.post('https://oauth2.googleapis.com/token', timeout=10, data={
            'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': assertion})
        r.raise_for_status()
        data = r.json()
        _TOKEN_CACHE[email] = (data['access_token'], now + int(data.get('expires_in', 3600)))
        return data['access_token']

    def _send(self, title, body, data=None):
        """Android gets a DATA-ONLY message so the app itself raises a looping
        ringtone notification (an FCM `notification` block can only play a sound once).
        iOS gets a normal alert with the bundled alert_ring.wav (max 30 s, OS limit)."""
        self.ensure_one()
        icp = self.env['ir.config_parameter'].sudo()
        raw = icp.get_param('cctv_mobile_push.service_account_json')
        if not raw:
            _logger.warning('cctv_mobile_push: service account JSON not configured')
            return False
        ring = icp.get_param('cctv_mobile_push.ring', '1') not in ('0', 'false', 'False')
        try:
            info = json.loads(raw)
            token = self._access_token(info)
            payload = dict(data or {}, title=title, body=body, ring='1' if ring else '0')
            message = {'token': self.token, 'data': {k: str(v) for k, v in payload.items()}}
            if self.platform == 'ios':
                message['apns'] = {'headers': {'apns-priority': '10'}, 'payload': {'aps': {
                    'alert': {'title': title, 'body': body},
                    'sound': 'alert_ring.wav' if ring else 'default'}}}
            else:
                message['android'] = {'priority': 'HIGH', 'ttl': '60s'}
            r = requests.post(
                'https://fcm.googleapis.com/v1/projects/%s/messages:send' % info['project_id'],
                headers={'Authorization': 'Bearer ' + token}, json={'message': message}, timeout=10)
            if r.status_code in (400, 404) and ('UNREGISTERED' in r.text or 'INVALID_ARGUMENT' in r.text):
                _logger.info('cctv_mobile_push: dropping dead token %s', self.id)
                self.unlink()
                return False
            r.raise_for_status()
            return True
        except Exception:
            _logger.exception('cctv_mobile_push: FCM send failed')
            return False

    @api.model
    def _push_alerts(self, alert_ids):
        """Runs after the alert transaction committed (see cctv_alert_ext)."""
        alerts = self.env['cctv.alert'].browse(alert_ids).exists()
        devices = self.search([]).filtered(
            lambda d: d.user_id.active and d.user_id.has_group('cctv_management.group_cctv_operator'))
        for alert in alerts:
            body = '%s%s' % (alert.name or '', (' - ' + alert.camera_id.name) if alert.camera_id else '')
            for dev in devices:
                dev._send('%s alert' % dict(alert._fields['severity'].selection).get(alert.severity, ''),
                          body, {'type': 'alert', 'alert_id': alert.id, 'severity': alert.severity})
