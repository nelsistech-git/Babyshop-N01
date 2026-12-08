# -*- coding: utf-8 -*-
"""Attendance -> payroll bridge.

Works with whatever payroll you run, because it never inherits a payroll model:
* it computes one summary per employee and period (present / absent / leave days, late and early-leave counts and minutes,
  worked and overtime hours, deduction days under your policy) from hr.attendance (face + manual punches);
* if the model hr.payslip exists (Odoo Enterprise payroll, OCA payroll, a community payroll or your own HRMS)
  it writes those figures into every DRAFT payslip as worked-day lines and input lines with codes ATT_*,
  re-checked every few minutes, so a salary rule can use them with no manual work.
"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..utils.payroll_calc import summarize

_logger = logging.getLogger(__name__)

# code -> (label, kind)   kind: 'days' | 'hours' | 'count'
LINES = [
    ('ATT_PRESENT', 'Attendance - days present', 'days', 'present_days'),
    ('ATT_ABSENT', 'Attendance - days absent', 'days', 'absent_days'),
    ('ATT_LEAVE', 'Attendance - days on approved leave', 'days', 'leave_days'),
    ('ATT_DEDUCT_DAYS', 'Attendance - deduction days (policy)', 'days', 'deduct_days'),
    ('ATT_LATE_COUNT', 'Attendance - late arrivals', 'count', 'late_count'),
    ('ATT_LATE_MIN', 'Attendance - late minutes', 'count', 'late_minutes'),
    ('ATT_EARLY_COUNT', 'Attendance - early departures', 'count', 'early_count'),
    ('ATT_EARLY_MIN', 'Attendance - early-departure minutes', 'count', 'early_minutes'),
    ('ATT_OT_HOURS', 'Attendance - overtime hours', 'hours', 'overtime_hours'),
    ('ATT_OFFDAY_HOURS', 'Attendance - hours worked on off days / holidays', 'hours', 'offday_hours'),
    ('ATT_WORKED_HOURS', 'Attendance - total worked hours', 'hours', 'worked_hours'),
    ('ATT_EXPECTED_DAYS', 'Attendance - expected working days', 'days', 'expected_days'),
]


class CctvPayrollAttendance(models.Model):
    _name = 'cctv.payroll.attendance'
    _description = 'Attendance summary for payroll'
    _inherit = ['mail.thread']
    _order = 'date_from desc, employee_id'

    name = fields.Char(compute='_compute_name', store=True)
    employee_id = fields.Many2one('hr.employee', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)
    date_from = fields.Date(required=True, index=True)
    date_to = fields.Date(required=True, index=True)
    state = fields.Selection([('draft', 'Draft (recalculated automatically)'), ('confirmed', 'Confirmed (frozen)')],
                             default='draft', tracking=True, index=True)

    expected_days = fields.Float(digits=(16, 2))
    present_days = fields.Float(digits=(16, 2))
    absent_days = fields.Float(digits=(16, 2))
    leave_days = fields.Float(digits=(16, 2), string='Approved leave days')
    late_count = fields.Integer(string='Late arrivals')
    late_minutes = fields.Float(digits=(16, 1))
    early_count = fields.Integer(string='Early departures')
    early_minutes = fields.Float(digits=(16, 1))
    worked_hours = fields.Float(digits=(16, 2))
    overtime_hours = fields.Float(digits=(16, 2))
    offday_hours = fields.Float(digits=(16, 2), string='Off-day hours')
    deduct_days = fields.Float(digits=(16, 2), string='Deduction days', tracking=True,
                               help='Absent days plus the days made up by late / early departures under the policy in Settings.')
    manual_adjust_days = fields.Float(digits=(16, 2), string='HR adjustment (days)',
                                      help='HR can add or remove deduction days (for example a forgiven late). Added to Deduction days.')
    total_deduct_days = fields.Float(compute='_compute_total', store=True, digits=(16, 2))
    computed_on = fields.Datetime(readonly=True)
    note = fields.Text()
    payslip_count = fields.Integer(compute='_compute_payslip_count')

    _sql_constraints = [('period_uniq', 'unique(employee_id, date_from, date_to)',
                         'This employee already has a summary for that period.')]

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s  %s → %s' % (rec.employee_id.name or '', rec.date_from or '', rec.date_to or '')

    @api.depends('deduct_days', 'manual_adjust_days')
    def _compute_total(self):
        for rec in self:
            rec.total_deduct_days = max(rec.deduct_days + rec.manual_adjust_days, 0.0)

    def _compute_payslip_count(self):
        for rec in self:
            rec.payslip_count = len(rec._payslips()) if 'hr.payslip' in self.env else 0

    # ------------------------------------------------------------------ calculation
    @api.model
    def _employee_tz(self, emp):
        name = emp.tz or emp.resource_calendar_id.tz or self.env.user.tz or 'UTC'
        try:
            return pytz.timezone(name)
        except pytz.UnknownTimeZoneError:
            return pytz.utc

    @api.model
    def _day_infos(self, emp, date_from, date_to):
        """One info dict per calendar day (see utils.payroll_calc) and the shift length in hours."""
        tz = self._employee_tz(emp)
        Att = self.env['hr.attendance'].sudo()
        mon = self.env['cctv.employee.monitor'].sudo().search([('employee_id', '=', emp.id)], limit=1)
        cal = emp.resource_calendar_id

        def to_utc(d):
            return tz.localize(datetime.combine(d, datetime.min.time())).astimezone(pytz.utc).replace(tzinfo=None)

        start_utc, end_utc = to_utc(date_from), to_utc(date_to + timedelta(days=1))
        by_day = defaultdict(list)
        for a in Att.search([('employee_id', '=', emp.id), ('check_in', '>=', start_utc), ('check_in', '<', end_utc)],
                            order='check_in'):
            local = pytz.utc.localize(a.check_in).astimezone(tz).date()
            by_day[local].append(a)

        if mon:
            shift = (mon.shift_end - mon.shift_start) if mon.shift_end > mon.shift_start else (mon.shift_end + 24 - mon.shift_start)
            if mon.break_end > mon.break_start:
                shift -= (mon.break_end - mon.break_start)
        else:
            shift = cal.hours_per_day if cal and cal.hours_per_day else 8.0
        calendar_days = {int(x.dayofweek) for x in cal.attendance_ids} if cal else {0, 1, 2, 3, 4}
        if not calendar_days:
            calendar_days = {0, 1, 2, 3, 4}
        today = pytz.utc.localize(fields.Datetime.now()).astimezone(tz).date()

        days = []
        d = date_from
        while d <= min(date_to, today):
            day_start, day_end = to_utc(d), to_utc(d + timedelta(days=1))
            if mon:
                s, e = mon._shift_window(d)
                weekday_ok = bool(getattr(mon, 'work_' + ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')[d.weekday()]))
                expected = bool(mon._is_expected_to_work(d, s, e))
            else:
                weekday_ok = d.weekday() in calendar_days
                expected = weekday_ok
            holiday, leave = (False, False)
            if weekday_ok:
                holiday, leave = self._is_holiday_or_leave(emp, cal, day_start, day_end)
                if not mon:
                    expected = not (holiday or leave)      # the CCTV shift logic already covers both when a shift exists
            atts = by_day.get(d, [])
            wh = sum(a.worked_hours or 0.0 for a in atts)
            first = atts[0] if atts else None
            info = {'date': d, 'expected': expected, 'on_leave': bool(leave and not holiday), 'worked_hours': wh,
                    'present': bool(atts), 'late_minutes': 0.0, 'is_late': False, 'early_minutes': 0.0, 'left_early': False}
            if first is not None and 'cctv_late_minutes' in first._fields:
                info['late_minutes'] = first.cctv_late_minutes or 0.0
                info['is_late'] = bool(first.cctv_is_late)
                last = atts[-1]
                info['early_minutes'] = last.cctv_early_minutes or 0.0
                info['left_early'] = bool(last.cctv_left_early)
            days.append(info)
            d += timedelta(days=1)
        return days, shift

    @api.model
    def _is_holiday_or_leave(self, emp, cal, start, end):
        """(public holiday?, approved leave?) for a local day given as naive-UTC bounds."""
        dom = [('resource_id', '=', False), ('date_from', '<', end), ('date_to', '>', start)]
        dom += ['|', ('calendar_id', '=', False), ('calendar_id', '=', cal.id)] if cal else [('calendar_id', '=', False)]
        holiday = bool(self.env['resource.calendar.leaves'].sudo().search_count(dom))
        leave = False
        if 'hr.leave' in self.env:
            leave = bool(self.env['hr.leave'].sudo().search_count([
                ('employee_id', '=', emp.id), ('state', '=', 'validate'), ('date_from', '<', end), ('date_to', '>', start)]))
        return holiday, leave

    @api.model
    def figures(self, emp, date_from, date_to):
        cfg = self.env['cctv.attendance.config']
        days, shift = self._day_infos(emp, date_from, date_to)
        return summarize(days, shift_hours=shift, late_per_absent=cfg.param('late_per_absent'),
                         early_per_absent=cfg.param('early_per_absent'), ot_min_minutes=cfg.param('overtime_min_minutes'))

    def recompute(self):
        for rec in self.filtered(lambda r: r.state == 'draft'):
            vals = self.figures(rec.employee_id, rec.date_from, rec.date_to)
            vals['computed_on'] = fields.Datetime.now()
            rec.write(vals)
        return True

    @api.model
    def get_or_compute(self, emp, date_from, date_to):
        rec = self.sudo().search([('employee_id', '=', emp.id), ('date_from', '=', date_from), ('date_to', '=', date_to)], limit=1)
        if not rec:
            rec = self.sudo().create({'employee_id': emp.id, 'date_from': date_from, 'date_to': date_to})
        if rec.state == 'draft':
            rec.recompute()
        return rec

    # ------------------------------------------------------------------ buttons
    def action_confirm(self):
        self.recompute()
        self.write({'state': 'confirmed'})
        return True

    def action_reset(self):
        self.write({'state': 'draft'})
        self.recompute()
        return True

    def action_recompute(self):
        self.recompute()
        return True

    def action_sync_payslips(self):
        if 'hr.payslip' not in self.env:
            raise UserError(_('No payroll is installed here (model hr.payslip not found). The figures stay available on this screen '
                              'and through the API.'))
        n = sum(self.env['cctv.payroll.attendance']._sync_payslip(p) for rec in self for p in rec._payslips())
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('Payroll'), 'message': _('%s payslip(s) updated.') % n, 'type': 'success'}}

    def action_open_payslips(self):
        self.ensure_one()
        if 'hr.payslip' not in self.env:
            raise UserError(_('No payroll is installed here.'))
        return {'type': 'ir.actions.act_window', 'name': _('Payslips'), 'res_model': 'hr.payslip',
                'view_mode': 'tree,form', 'domain': [('id', 'in', self._payslips().ids)]}

    def _payslips(self):
        self.ensure_one()
        if 'hr.payslip' not in self.env:
            return self.env['cctv.payroll.attendance']
        return self.env['hr.payslip'].sudo().search([('employee_id', '=', self.employee_id.id),
                                                      ('date_from', '=', self.date_from), ('date_to', '=', self.date_to)])

    # ------------------------------------------------------------------ push into payslips
    @api.model
    def _line_values(self, summary):
        """code -> (label, days, hours, amount) from a summary, honouring the HR adjustment."""
        out = {}
        for code, label, kind, field in LINES:
            val = summary.total_deduct_days if field == 'deduct_days' else summary[field]
            out[code] = (label, val if kind == 'days' else 0.0, val if kind == 'hours' else 0.0, float(val))
        return out

    @api.model
    def _type_for(self, model, code, label):
        """Enterprise payroll needs a work-entry type / input type record per code; created once."""
        Type = self.env[model].sudo()
        rec = Type.search([('code', '=', code)], limit=1)
        if not rec:
            vals = {'name': label, 'code': code}
            if model == 'hr.work.entry.type' and 'is_leave' in Type._fields:
                vals['is_leave'] = False
            rec = Type.create(vals)
        return rec

    @api.model
    def _sync_payslip(self, slip):
        """Make the ATT_* lines of one draft payslip match its attendance summary. Returns 1 if changed else 0."""
        emp = slip.employee_id
        if not emp or not slip.date_from or not slip.date_to:
            return 0
        summary = self.get_or_compute(emp, slip.date_from, slip.date_to)
        if not (summary.expected_days or summary.present_days):
            return 0
        values = self._line_values(summary)
        WD, IN = self.env['hr.payslip.worked_days'], self.env['hr.payslip.input']
        wd_f, in_f = WD._fields, IN._fields
        contract = slip['contract_id'] if 'contract_id' in slip._fields else False
        if ('contract_id' in wd_f and wd_f['contract_id'].required or 'contract_id' in in_f and in_f['contract_id'].required) \
                and not contract:
            _logger.info('payslip %s has no contract; attendance lines skipped', slip.display_name)
            return 0

        def key_wd(l):
            return (l.code, round(l.number_of_days, 2), round(l.number_of_hours, 2))

        def key_in(l):
            return (l.code, round(l.amount, 2))

        have_wd = {l.code: key_wd(l) for l in slip.worked_days_line_ids if (l.code or '').startswith('ATT_')}
        have_in = {l.code: key_in(l) for l in slip.input_line_ids if (l.code or '').startswith('ATT_')}
        want_wd = {c: (c, round(d, 2), round(h, 2)) for c, (_label, d, h, _amt) in values.items() if d or h}
        want_in = {c: (c, round(a, 2)) for c, (_l, _d, _h, a) in values.items()}
        if have_wd == want_wd and have_in == want_in:
            return 0

        slip = slip.sudo()
        slip.worked_days_line_ids.filtered(lambda l: (l.code or '').startswith('ATT_')).unlink()
        slip.input_line_ids.filtered(lambda l: (l.code or '').startswith('ATT_')).unlink()
        wd_cmds, in_cmds = [], []
        for code, (label, days, hours, amount) in values.items():
            if code in want_wd:
                v = {'payslip_id': slip.id, 'name': label, 'number_of_days': days, 'number_of_hours': hours}
                if 'work_entry_type_id' in wd_f:
                    v['work_entry_type_id'] = self._type_for('hr.work.entry.type', code, label).id
                else:
                    v['code'] = code
                if 'contract_id' in wd_f and contract:
                    v['contract_id'] = contract.id
                wd_cmds.append((0, 0, v))
            v = {'payslip_id': slip.id, 'name': label, 'amount': amount}
            if 'input_type_id' in in_f:
                v['input_type_id'] = self._type_for('hr.payslip.input.type', code, label).id
            else:
                v['code'] = code
            if 'contract_id' in in_f and contract:
                v['contract_id'] = contract.id
            in_cmds.append((0, 0, v))
        slip.write({'worked_days_line_ids': wd_cmds, 'input_line_ids': in_cmds})
        if hasattr(slip, 'message_post'):
            slip.message_post(body=_('Attendance figures synced: present %(p)s, absent %(a)s, deduction days %(d)s, late %(l)s, '
                                     'overtime %(o)s h. Press Compute Sheet to use them.') % {
                'p': summary.present_days, 'a': summary.absent_days, 'd': summary.total_deduct_days,
                'l': summary.late_count, 'o': summary.overtime_hours})
        return 1

    @api.model
    def cron_sync_payslips(self):
        """Every few minutes: draft payslips get current attendance figures (no manual step)."""
        if 'hr.payslip' not in self.env:
            return
        if not self.env['cctv.attendance.config'].param('payroll_auto_sync'):
            return
        slips = self.env['hr.payslip'].sudo().search([('state', 'in', ('draft', 'verify'))])
        done = 0
        for slip in slips:
            try:
                with self.env.cr.savepoint():
                    done += self._sync_payslip(slip)
            except Exception:
                _logger.exception('attendance sync failed for payslip %s', slip.id)
        if done:
            _logger.info('attendance figures synced into %s payslip(s)', done)

    # ------------------------------------------------------------------ month-end generation
    @api.model
    def generate_period(self, date_from, date_to, employees=None):
        emps = employees or self._payroll_employees(date_from, date_to)
        recs = self.browse()
        for emp in emps:
            recs |= self.get_or_compute(emp, date_from, date_to)
        return recs

    @api.model
    def _payroll_employees(self, date_from, date_to):
        """Employees with a face entry, a CCTV shift, or any attendance in the period."""
        Emp = self.env['hr.employee'].sudo()
        ids = set(self.env['cctv.person'].sudo().search([('employee_id', '!=', False), ('person_type', '=', 'employee')]).mapped('employee_id').ids)
        ids |= set(self.env['cctv.employee.monitor'].sudo().search([]).mapped('employee_id').ids)
        att = self.env['hr.attendance'].sudo().search([('check_in', '>=', fields.Datetime.to_datetime(date_from)),
                                                       ('check_in', '<', fields.Datetime.to_datetime(date_to + timedelta(days=1)))])
        ids |= set(att.mapped('employee_id').ids)
        return Emp.browse(sorted(ids)).filtered('active')

    @api.model
    def cron_generate_previous_month(self):
        """On the first days of a month make sure last month's summaries exist (HR then confirms them)."""
        today = fields.Date.context_today(self)
        if today.day > 5:
            return
        last_end = today.replace(day=1) - timedelta(days=1)
        self.generate_period(last_end.replace(day=1), last_end)


class CctvPayrollAttendanceGenerate(models.TransientModel):
    _name = 'cctv.payroll.attendance.generate'
    _description = 'Generate attendance summaries for payroll'

    date_from = fields.Date(required=True, default=lambda s: (fields.Date.context_today(s).replace(day=1) - timedelta(days=1)).replace(day=1))
    date_to = fields.Date(required=True, default=lambda s: fields.Date.context_today(s).replace(day=1) - timedelta(days=1))
    employee_ids = fields.Many2many('hr.employee', string='Only these employees', help='Empty = everyone with a face entry, a shift or attendance in the period.')

    def action_generate(self):
        self.ensure_one()
        if self.date_to < self.date_from:
            raise UserError(_('The end date is before the start date.'))
        recs = self.env['cctv.payroll.attendance'].generate_period(self.date_from, self.date_to, self.employee_ids or None)
        return {'type': 'ir.actions.act_window', 'name': _('Attendance for payroll'), 'res_model': 'cctv.payroll.attendance',
                'view_mode': 'tree,pivot,form', 'domain': [('id', 'in', recs.ids)]}
