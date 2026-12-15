"""ZKTeco ADMS (T&A PUSH) endpoints.

A device is accepted only if a *confirmed* attendance.device with ADMS Push
enabled has its serial number. Serial numbers are not secrets: serve this over
HTTPS and, where possible, allow /iclock/ only from the office public IP.
"""
import hashlib
import logging

from datetime import datetime

from odoo import SUPERUSER_ID, fields, http
from odoo.http import request

_logger = logging.getLogger(__name__)

# the whole stored history can arrive in one upload after a reconnect
MAX_BODY = 16 * 1024 * 1024
ROUTE = {'type': 'http', 'auth': 'none', 'csrf': False, 'save_session': False}


def _reply(text, status=200):
    return request.make_response(text, headers=[('Content-Type', 'text/plain')], status=status)


def _body():
    body = request.httprequest.get_data().decode('utf-8', errors='replace')
    if not body and request.httprequest.form:
        # Sent as x-www-form-urlencoded: Odoo has already consumed the stream as a form.
        body = '&'.join('%s=%s' % (k, v) if v else k for k, v in request.httprequest.form.items(multi=True))
    return body


def _tz_hours(device):
    return datetime.now(device._adms_timezone()).utcoffset().total_seconds() / 3600


def _registry_code(serial):
    return hashlib.sha256(serial.encode()).hexdigest()[:10]


def _device(serial):
    if not request.db or not serial:
        return None
    request.update_env(user=SUPERUSER_ID)
    device = request.env['attendance.device'].search([
        ('serialnumber', '=', serial),
        ('adms_enabled', '=', True),
        ('state', '=', 'confirmed')], limit=1)
    if not device:
        _logger.warning('ADMS request from unregistered serial %r', serial)
        return None
    device.adms_last_seen = fields.Datetime.now()
    return device


class IClockController(http.Controller):

    @http.route(['/iclock/cdata', '/iclock/cdata.aspx'], methods=['GET', 'POST'], **ROUTE)
    def cdata(self, **kwargs):
        args = request.httprequest.args
        serial = args.get('SN')
        device = _device(serial)
        if not device:
            return _reply('UNKNOWN DEVICE', 403)

        if request.httprequest.method == 'GET':
            return _reply('\n'.join([
                'GET OPTION FROM: %s' % serial,
                'ATTLOGStamp=None',
                'OPERLOGStamp=9999',
                'ErrorDelay=60',
                'Delay=30',
                'TransTimes=00:00;12:00',
                'TransInterval=1',
                'TransFlag=TransData AttLog',
                'TimeZone=%g' % _tz_hours(device),
                'Realtime=1',
                'Encrypt=None',
            ]) + '\n')

        table = (args.get('table') or '').upper()
        if table not in ('ATTLOG', 'RTLOG'):
            return _reply('OK')
        if (request.httprequest.content_length or 0) > MAX_BODY:
            return _reply('TOO LARGE', 413)
        body = _body()
        count = device._adms_import_attlog(body)
        return _reply('OK: %s' % count)

    @http.route(['/iclock/getrequest', '/iclock/getrequest.aspx'], methods=['GET'], **ROUTE)
    def getrequest(self, **kwargs):
        if not _device(request.httprequest.args.get('SN')):
            return _reply('UNKNOWN DEVICE', 403)
        return _reply('OK')

    @http.route(['/iclock/devicecmd', '/iclock/devicecmd.aspx'], methods=['POST'], **ROUTE)
    def devicecmd(self, **kwargs):
        if not _device(request.httprequest.args.get('SN')):
            return _reply('UNKNOWN DEVICE', 403)
        return _reply('OK')

    # PUSH 3.x (newer firmware, and A&C PUSH mode): register, then fetch the settings
    @http.route('/iclock/registry', methods=['GET', 'POST'], **ROUTE)
    def registry(self, **kwargs):
        serial = request.httprequest.args.get('SN')
        if not _device(serial):
            return _reply('UNKNOWN DEVICE', 403)
        return _reply('RegistryCode=%s' % _registry_code(serial))

    @http.route('/iclock/push', methods=['GET', 'POST'], **ROUTE)
    def push_config(self, **kwargs):
        serial = request.httprequest.args.get('SN')
        device = _device(serial)
        if not device:
            return _reply('UNKNOWN DEVICE', 403)
        return _reply('\n'.join([
            'ServerVersion=3.1.1',
            'ServerName=ADMS',
            'PushVersion=3.1.1',
            'ErrorDelay=60',
            'RequestDelay=30',
            'TransTimes=00:00\t12:00',
            'TransInterval=1',
            'TransTables=User\tTransaction',
            'Realtime=1',
            'SessionID=%s' % _registry_code(serial),
            'TimeoutSec=10',
            'TimeZone=%g' % _tz_hours(device),
        ]) + '\n')

    @http.route('/iclock/ping', methods=['GET'], **ROUTE)
    def ping(self, **kwargs):
        return _reply('OK')
