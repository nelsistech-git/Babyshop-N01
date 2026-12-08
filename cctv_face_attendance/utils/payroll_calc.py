# -*- coding: utf-8 -*-
"""Attendance figures for payroll (pure Python, no Odoo imports, unit-tested).

`days` is one dict per calendar day of the period:
    expected        True if the employee should work (working weekday, no holiday, no approved leave)
    on_leave        True if an approved leave covers a day that would otherwise be a working day
    worked_hours    hours worked that day (0 when absent)
    late_minutes    minutes late at the first check-in (0 if on time)
    early_minutes   minutes before shift end at the last check-out (0 if none)
    left_early      True when early_minutes exceeded the grace
    is_late         True when late_minutes exceeded the grace
"""


def summarize(days, shift_hours=8.0, late_per_absent=3, early_per_absent=0, ot_min_minutes=30):
    res = {'expected_days': 0, 'present_days': 0, 'absent_days': 0, 'leave_days': 0,
           'late_count': 0, 'late_minutes': 0.0, 'early_count': 0, 'early_minutes': 0.0,
           'worked_hours': 0.0, 'overtime_hours': 0.0, 'offday_hours': 0.0}
    for d in days:
        wh = float(d.get('worked_hours') or 0.0)
        res['worked_hours'] += wh
        if d.get('on_leave'):
            res['leave_days'] += 1
        if not d.get('expected'):
            res['offday_hours'] += wh           # worked on a weekly off / holiday / leave day
            continue
        res['expected_days'] += 1
        if wh > 0 or d.get('present'):
            res['present_days'] += 1
            if d.get('is_late'):
                res['late_count'] += 1
                res['late_minutes'] += float(d.get('late_minutes') or 0.0)
            if d.get('left_early'):
                res['early_count'] += 1
                res['early_minutes'] += float(d.get('early_minutes') or 0.0)
            extra = wh - float(shift_hours or 0.0)
            if extra * 60.0 >= max(ot_min_minutes, 0):
                res['overtime_hours'] += extra
        else:
            res['absent_days'] += 1
    deduct = float(res['absent_days'])
    if late_per_absent and late_per_absent > 0:
        deduct += res['late_count'] // late_per_absent
    if early_per_absent and early_per_absent > 0:
        deduct += res['early_count'] // early_per_absent
    res['deduct_days'] = deduct
    for k in ('late_minutes', 'early_minutes', 'worked_hours', 'overtime_hours', 'offday_hours', 'deduct_days'):
        res[k] = round(res[k], 2)
    return res
