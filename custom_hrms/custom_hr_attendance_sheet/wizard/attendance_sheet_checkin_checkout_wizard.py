from odoo import models, fields, api
from odoo.exceptions import UserError
from datetime import date, timedelta
import calendar
import io
import base64
import pytz
from odoo.http import request


class AttendanceSheetCheckInOutWizard(models.TransientModel):
    _name = 'attendance.sheet.checkin.checkout.wizard'
    _description = 'Attendance Sheet Check In / Check Out Wizard'

    date_from = fields.Date(
        string='Date From',
        required=True,
        default=lambda self: date.today().replace(day=1)
    )
    date_to = fields.Date(
        string='Date To',
        required=True,
        default=lambda self: date.today().replace(
            day=calendar.monthrange(date.today().year, date.today().month)[1]
        )
    )
    department_id = fields.Many2one('hr.department', string='Department')
    job_id = fields.Many2one('hr.job', string='Designation')
    id_card_no = fields.Char(string='Employee ID')
    employee_ids = fields.Many2many('hr.employee', string='Employees')
    location = fields.Char(string='Location')
    shift = fields.Selection([
        ('day', 'Day Shift'),
        ('night', 'Night Shift'),
    ], string='Shift')

    def action_download_excel(self):
        report_data = self._get_report_data()

        try:
            import xlsxwriter
        except ImportError:
            raise UserError("xlsxwriter library is not installed.")

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        sheet = workbook.add_worksheet('Attendance')

        # ── Formats ──────────────────────────────────────────────
        fmt_title = workbook.add_format({
            'bold': True, 'font_size': 12, 'font_name': 'Arial'
        })
        fmt_header = workbook.add_format({
            'bold': True, 'bg_color': '#F0F0F0',
            'border': 1, 'align': 'center', 'valign': 'vcenter',
            'font_name': 'Arial', 'font_size': 8, 'text_wrap': True
        })
        fmt_sl = workbook.add_format({
            'border': 1, 'align': 'center', 'valign': 'vcenter',
            'font_name': 'Arial', 'font_size': 8
        })
        fmt_text = workbook.add_format({
            'border': 1, 'valign': 'vcenter',
            'font_name': 'Arial', 'font_size': 8
        })
        fmt_in = workbook.add_format({
            'bold': True, 'border': 1, 'align': 'center',
            'font_color': '#006400', 'font_name': 'Arial', 'font_size': 8
        })
        fmt_out = workbook.add_format({
            'bold': True, 'border': 1, 'align': 'center',
            'font_color': '#8B0000', 'font_name': 'Arial', 'font_size': 8
        })
        fmt_cell = workbook.add_format({
            'border': 1, 'align': 'center', 'font_name': 'Arial', 'font_size': 8
        })

        date_headers = report_data['date_headers']
        employees = report_data['employees']
        n_dates = len(date_headers)
        # Columns: SL, Employee ID, Employee Name, Department, Designation, IN/OUT label, then dates
        last_col = 6 + n_dates - 1

        # ── Title rows ────────────────────────────────────────────
        sheet.merge_range(0, 0, 0, last_col, 'Attendance Report', fmt_title)
        sheet.merge_range(1, 0, 1, last_col,
                          'For the month of ' + self.date_from.strftime('%B - %Y'), fmt_title)

        header_row = 2

        if self.location:
            sheet.merge_range(header_row, 0, header_row, last_col, self.location, fmt_title)
            header_row += 1

        if self.shift:
            shift_label = dict(self._fields['shift'].selection).get(self.shift, '')
            sheet.merge_range(header_row, 0, header_row, last_col, 'Shift: ' + shift_label, fmt_title)
            header_row += 1

        # ── Column widths ─────────────────────────────────────────
        sheet.set_column(0, 0, 4)   # SL
        sheet.set_column(1, 1, 10)  # Employee ID
        sheet.set_column(2, 2, 20)  # Employee Name
        sheet.set_column(3, 3, 15)  # Department
        sheet.set_column(4, 4, 15)  # Designation
        sheet.set_column(5, 5, 4)   # IN/OUT label
        sheet.set_column(6, 6 + n_dates - 1, 9)  # date columns

        # ── Header row ────────────────────────────────────────────
        sheet.write(header_row, 0, 'SL', fmt_header)
        sheet.write(header_row, 1, 'Employee ID', fmt_header)
        sheet.write(header_row, 2, 'Employee Name', fmt_header)
        sheet.write(header_row, 3, 'Department', fmt_header)
        sheet.write(header_row, 4, 'Designation', fmt_header)
        sheet.write(header_row, 5, '', fmt_header)
        for col_idx, dh in enumerate(date_headers):
            sheet.write(header_row, 6 + col_idx, dh, fmt_header)

        # ── Data rows ─────────────────────────────────────────────
        current_row = header_row + 1
        for emp in employees:
            # IN row
            sheet.merge_range(
                current_row, 0, current_row + 1, 0,
                emp['sl'], fmt_sl
            )
            sheet.merge_range(
                current_row, 1, current_row + 1, 1,
                emp['id_card_no'], fmt_sl
            )
            sheet.merge_range(
                current_row, 2, current_row + 1, 2,
                emp['name'], fmt_text
            )
            sheet.merge_range(
                current_row, 3, current_row + 1, 3,
                emp['department'], fmt_text
            )
            sheet.merge_range(
                current_row, 4, current_row + 1, 4,
                emp['designation'], fmt_text
            )
            sheet.write(current_row, 5, 'IN', fmt_in)
            for col_idx, d in enumerate(emp['dates']):
                sheet.write(current_row, 6 + col_idx, d['check_in'], fmt_cell)

            # OUT row
            sheet.write(current_row + 1, 5, 'OUT', fmt_out)
            for col_idx, d in enumerate(emp['dates']):
                sheet.write(current_row + 1, 6 + col_idx, d['check_out'], fmt_cell)

            current_row += 2

        workbook.close()
        output.seek(0)
        file_data = base64.b64encode(output.read()).decode('utf-8')

        # Create attachment and trigger download
        filename = 'Attendance_{}_{}.xlsx'.format(
            self.date_from.strftime('%Y%m%d'),
            self.date_to.strftime('%Y%m%d')
        )
        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': file_data,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/{}?download=true'.format(attachment.id),
            'target': 'self',
        }

    def _get_report_data(self):
        user_tz = self.env.user.tz or 'UTC'
        local_tz = pytz.timezone(user_tz)
        date_from = self.date_from
        date_to = self.date_to
        date_list = []
        current = date_from
        while current <= date_to:
            date_list.append(current)
            current += timedelta(days=1)

        domain = [('active', '=', True)]
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
        if self.job_id:
            domain.append(('job_id', '=', self.job_id.id))
        if self.id_card_no:
            domain.append(('id_card_no', 'ilike', self.id_card_no))
        if self.employee_ids:
            domain.append(('id', 'in', self.employee_ids.ids))
        employees = self.env['hr.employee'].search(domain, order='name asc')

        att_domain = [
            ('employee_id', 'in', employees.ids),
            ('check_in', '>=', str(date_from) + ' 00:00:00'),
            ('check_in', '<=', str(date_to) + ' 23:59:59'),
        ]
        attendances = self.env['hr.attendance'].search(att_domain)

        # Time based shift filter (UTC+6 = BD time)
        if self.shift:
            filtered = []
            for att in attendances:
                local_hour = (att.check_in.hour + 6) % 24  # UTC to BD
                if self.shift == 'day' and 7 <= local_hour < 20:
                    filtered.append(att)
                elif self.shift == 'night' and (local_hour >= 20 or local_hour < 7):
                    filtered.append(att)
            attendances = filtered

        att_map = {}
        for att in attendances:
            emp_id = att.employee_id.id
            att_date = att.check_in.date()

            check_in_local = att.check_in and pytz.utc.localize(att.check_in).astimezone(local_tz)
            check_out_local = att.check_out and pytz.utc.localize(att.check_out).astimezone(local_tz)
            att_date = check_in_local.date() if check_in_local else att.check_in.date()

            if emp_id not in att_map:
                att_map[emp_id] = {}
            date_str = str(att_date)
            if date_str not in att_map[emp_id]:
                att_map[emp_id][date_str] = {
                    'check_in': check_in_local.strftime('%I:%M %p') if check_in_local else '',
                    'check_out': check_out_local.strftime('%I:%M %p') if check_out_local else '',
                }

        employee_data = []
        for idx, emp in enumerate(employees):
            row_dates = []
            for d in date_list:
                date_str = str(d)
                emp_att = att_map.get(emp.id, {}).get(date_str, {})
                row_dates.append({
                    'date': d.strftime('%d'),
                    'check_in': emp_att.get('check_in', ''),
                    'check_out': emp_att.get('check_out', ''),
                })
            employee_data.append({
                'sl': idx + 1,
                'id_card_no': emp.id_card_no or '',
                'name': emp.name,
                'department': emp.department_id.name if emp.department_id else '',
                'designation': emp.job_id.name if emp.job_id else '',
                'dates': row_dates,
            })

        return {
            'date_headers': [d.strftime('%-m/%-d/%Y') for d in date_list],
            'employees': employee_data,
        }