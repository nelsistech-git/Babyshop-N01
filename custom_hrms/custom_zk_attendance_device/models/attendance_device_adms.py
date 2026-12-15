import logging
from datetime import datetime

import pytz

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class AttendanceDevice(models.Model):
    _inherit = 'attendance.device'

    # typed by hand for ADMS devices; the base module makes it readonly
    serialnumber = fields.Char(readonly=False, copy=False)
    adms_enabled = fields.Boolean(string='ADMS Push', tracking=True,
                                  help='The device sends its punches to Odoo; Odoo never connects to it.')
    adms_last_seen = fields.Datetime(string='ADMS Last Seen', readonly=True, copy=False)

    def action_attendance_download(self):
        # The scheduled download must not try to reach push devices.
        pull = self.filtered(lambda d: not d.adms_enabled)
        return super(AttendanceDevice, pull).action_attendance_download()

    def _adms_timezone(self):
        self.ensure_one()
        return pytz.timezone(self.tz or 'Asia/Dhaka')

    @api.model
    def _adms_state(self, code):
        """Attendance state for a punch code, created the first time a device sends it."""
        State = self.env['attendance.state']
        state = State.search([('code', '=', code)], limit=1)
        if not state:
            # the base module allows one state per (type, activity), so use its own activity
            name = 'Device Punch %s' % code
            Activity = self.env['attendance.activity']
            activity = Activity.search([('name', '=', name)], limit=1) or Activity.create({'name': name})
            state = State.create({'name': name, 'code': code, 'type': 'checkin', 'activity_id': activity.id})
        return state

    def _adms_device_user(self, pin):
        self.ensure_one()
        DeviceUser = self.env['attendance.device.user'].with_context(active_test=False)
        user = DeviceUser.search([('device_id', '=', self.id), ('user_id', '=', pin)], limit=1)
        if not user:
            user = DeviceUser.create({
                'name': pin,
                'user_id': pin,
                'uid': int(pin) if pin.isdigit() and int(pin) < 2 ** 31 else 0,
                'device_id': self.id,
            })
        # Only employee_id is written: writing 'name' would make the base module call the device.
        if not user.employee_id:
            employee = self.env['hr.employee'].search([('device_user_id', '=', pin)], limit=1)
            if employee and not DeviceUser.search_count(
                    [('device_id', '=', self.id), ('employee_id', '=', employee.id)]):
                user.write({'employee_id': employee.id})
        return user

    @staticmethod
    def _adms_parse_line(line):
        """One punch as (pin, time text, status, verify), or None if it is not a punch.

        T&A PUSH sends: PIN <tab> time <tab> status <tab> verify ...
        PUSH 3.x / A&C sends: time=.. <tab> pin=.. <tab> event=.. <tab> inoutstatus=.. <tab> verifytype=..
        """
        parts = [p.strip() for p in line.split('\t')]
        if '=' in parts[0]:
            data = dict((k.strip().lower(), v.strip()) for k, _sep, v in (p.partition('=') for p in parts))
            event = data.get('event', '')
            # access control events 20-199 are refusals and alarms, not attendance
            if event.isdigit() and 20 <= int(event) <= 199:
                return None
            pin, when = data.get('pin', ''), data.get('time', '')
            status, verify = data.get('inoutstatus', ''), data.get('verifytype', '')
        else:
            if len(parts) < 2:
                return None
            pin, when = parts[0], parts[1]
            status = parts[2] if len(parts) > 2 else ''
            verify = parts[3] if len(parts) > 3 else ''
        # pin 0 is a door event or an unknown face
        if pin in ('', '0') or not when:
            return None
        return pin, when, status, verify

    def _adms_import_attlog(self, body):
        """Store the punches. Returns the number of lines received: the device
        sends the batch again unless all of it is acknowledged."""
        self.ensure_one()
        Punch = self.env['user.attendance']
        zone = self._adms_timezone()
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        stored = 0
        for line in lines:
            punch = self._adms_parse_line(line)
            if not punch:
                continue
            pin, when, status, verify = punch
            try:
                local = datetime.strptime(when, '%Y-%m-%d %H:%M:%S')
                code = int(status) if status else 255
            except ValueError:
                _logger.warning('Unreadable punch from %s: %r', self.serialnumber, line)
                continue
            stamp = zone.localize(local).astimezone(pytz.utc).replace(tzinfo=None)
            user = self._adms_device_user(pin)
            if Punch.search_count([('device_id', '=', self.id), ('user_id', '=', user.id),
                                   ('timestamp', '=', stamp)]):
                continue
            vals = {
                'device_id': self.id,
                'user_id': user.id,
                'timestamp': stamp,
                'status': code,
                'attendance_state_id': self._adms_state(code).id,
            }
            # only the values that exist in the base module's "Category" selection
            if verify in dict(Punch._fields['attendance_type'].selection) and verify not in ('20', '21', '22'):
                vals['attendance_type'] = verify
            Punch.create(vals)
            stored += 1
        if stored:
            self.last_attendance_download = fields.Datetime.now()
        return len(lines)
