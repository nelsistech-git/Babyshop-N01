# CCTV Face Attendance (cctv_face_attendance) - Odoo 17 Community

Bridge between **Smart CCTV Management** (`cctv_management`) and **HR Attendances** (`hr_attendance`).
Mark a camera as an attendance camera; employees recognised by the face service are checked in / out
automatically in the standard `hr.attendance` model.

## Install
1. Put `cctv_management` and `cctv_face_attendance` in the addons path, update the Apps list.
2. Install **CCTV Face Attendance** (depends on `cctv_management`, `hr_attendance`, `hr`).
3. Make sure the system parameter `cctv_management.api_key` is set (same key the AI service uses).
4. Install and start `face_attendance_service` (separate folder, see its README).

## Setup in Odoo (10 minutes)
1. **Employees**: each employee needs a clear photo on the employee form. Select employees in the
   list > Action > *Enrol for Face Attendance* (or Settings > Smart CCTV > Face Attendance > *Enrol all employees*).
2. **Cameras**: Smart CCTV > Configuration > Cameras > open camera > tick **Face Attendance Camera** and pick the role:
   * **Entry** - only checks in (camera at the entrance)
   * **Exit** - only checks out
   * **Single door** - toggles, with a minimum gap
   Cameras that merely see people walking past should not be attendance cameras.
3. **Check**: Smart CCTV > Face Attendance > *Enrolment Status* shows who is ready; the service reports
   employees whose photo it cannot use (no face, too small, several faces).
4. Settings > Smart CCTV > *Face Attendance* holds every threshold with explanations.

## How a punch is decided
`face service` -> several frames agree + quality gates + lead over the next person ->
`/cctv/api/attendance/punch` -> confidence band -> role/state rules -> `hr.attendance`.

| Match % | Result |
|---|---|
| >= 55 (default) | punch is made automatically |
| 45 - 55 | goes to *Needs Review*; HR approves or dismisses |
| < 45 | nothing happens |

Also: late punches (service was offline > 30 min) go to review; a forgotten check-out is closed at the last
time the person was seen (never "now") and flagged *Closed Automatically*; the first check-in of the day is
compared with the Monitoring Assignment shift for *Minutes After Shift Start* / *Late*.

## Sync with other HR modules
Everything is written to standard `hr.attendance` (`in_mode` / `out_mode` = *CCTV Face*), so Odoo overtime,
Time Off, attendance reports and any payroll that reads attendances (Enterprise `hr_payroll` with
work entries, OCA payroll, custom) see face punches exactly like manual ones. Community Odoo has no
built-in payroll; nothing here changes payslips by itself.

## Audit & privacy
Every punch keeps camera, match %, frames, and an evidence snapshot (Punch Log). Snapshots are purged after
`Keep punch snapshots (days)` (default 90). Optional *Require biometric consent*. Face photos are biometric
personal data: check local law and employment contracts.

## Tests
`odoo-bin -d <db> -u cctv_face_attendance --test-tags /cctv_face_attendance --stop-after-init` (31 tests).

## Several photos per employee (v1.2)
* **Employee form > Upload Photos** (or Face Attendance > Upload Face Photos, or the face entry's *Upload several photos*): select many images at once
  (Ctrl / Shift in the file dialog, or multi-select in the phone gallery). The face entry is created automatically when the employee has none.
* Checks per photo: must be a real JPEG / PNG / WEBP, within the size limit (default 8 MB), not already uploaded (fingerprint), and within the limit of extra photos
  per employee (default 15). Skipped photos are listed in the message. The first photo becomes the main photo when there is none (option).
* **Face Photos** button on the employee and **Face Attendance > Face Photo Gallery**: thumbnails, *Main photo* (swap), Delete, archive.
* Every add / change / delete bumps the gallery version, so the face service reloads the photos on its next poll. It then re-checks quality (face found, size, blur)
  and the result shows under *Enrolment Status*. The same gallery is used for recognition on attendance cameras; tracking of the person across cameras uses the face
  service's recognition, so it benefits from the extra angles too.
* Limits are in Settings > Face Attendance (Extra photos allowed per employee, Largest photo).
* Who can upload: HR attendance officers and above, HR / security managers, CCTV admins. Photos are biometric data: keep the consent setting that suits your policy.

## Attendance -> payroll (v1.3)
Odoo Community has no payroll of its own, so this bridge does not depend on one. It always builds the numbers; if a payroll with the model `hr.payslip`
is installed (Odoo Enterprise payroll, OCA payroll, a community payroll or your own HRMS) it also puts them into the payslips by itself.

**1. Attendance for Payroll** (Face Attendance menu): one line per employee and period with expected / present / absent / approved-leave days, late arrivals and minutes,
early departures and minutes, worked, overtime and off-day hours, and **deduction days** = absent days + (late arrivals / N) + (early departures / M).
N, M and the overtime threshold are in Settings > Face Attendance > Payroll (defaults: 3 lates = 1 day, early off, overtime after 30 min). *HR adjustment (days)*
forgives or adds deduction days. Draft lines recalculate on their own; **Confirm** freezes them. Expected days respect the CCTV shift
(Monitoring Assignment working days, grace), public holidays and approved Time Off; future days are not counted as absent.
The month before is prepared automatically in the first days of each month (or use *Generate for a Period*).

**2. Draft payslips fill themselves:** every 15 minutes (and *Send to Draft Payslips Now*) each draft / waiting payslip gets worked-day lines and input lines with these codes:
`ATT_PRESENT`, `ATT_ABSENT`, `ATT_LEAVE`, `ATT_DEDUCT_DAYS`, `ATT_LATE_COUNT`, `ATT_LATE_MIN`, `ATT_EARLY_COUNT`, `ATT_EARLY_MIN`, `ATT_OT_HOURS`, `ATT_OFFDAY_HOURS`,
`ATT_WORKED_HOURS`, `ATT_EXPECTED_DAYS`. The payslip chatter says what was synced. **Press Compute Sheet afterwards**: some payrolls rebuild their worked-day lines
on recompute; the next sync restores ours. Payslips that are done / paid are never touched, and a payslip without a contract is skipped.
On Enterprise payroll the bridge creates one work-entry type and one input type per code (once). Switch the automatic push off in Settings if you prefer to press the button.

**3. Use them in salary rules** (Python code, adjust to your structure. Write `inputs.CODE and inputs.CODE.amount or 0.0`: `inputs` is not a plain dict, so `'CODE' in inputs` fails. Tested with the OCA payroll):
```python
# Absence / late deduction (per day of basic salary)
result = -(contract.wage / 30.0) * (inputs.ATT_DEDUCT_DAYS and inputs.ATT_DEDUCT_DAYS.amount or 0.0)

# Overtime pay at 1.5x on an hourly rate of wage / (30 * 8)
result = (contract.wage / 240.0) * 1.5 * (inputs.ATT_OT_HOURS and inputs.ATT_OT_HOURS.amount or 0.0)
```
If your payroll is your own HRMS, call `env['cctv.payroll.attendance'].get_or_compute(employee, date_from, date_to)` and read the fields (present_days, absent_days,
total_deduct_days, overtime_hours ...), or read the draft / confirmed lines from the menu.

**Limits:** needs real check-ins and check-outs (an open attendance counts 0 hours). Leave days come from validated Time Off (hr_holidays). Which payroll
you run decides the last step (salary rule amounts), which only you can set. Tested against the OCA `payroll` module (lines synced, no duplicates on re-sync, salary rules computed, done payslips untouched); Enterprise payroll was not available to test, so try one employee on a copy first.

