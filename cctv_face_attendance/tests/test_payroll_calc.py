import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'utils'))
from payroll_calc import summarize  # noqa: E402


def day(expected=True, wh=0.0, late=0, early=0, is_late=False, left_early=False, on_leave=False):
    return {'expected': expected, 'worked_hours': wh, 'late_minutes': late, 'early_minutes': early,
            'is_late': is_late, 'left_early': left_early, 'on_leave': on_leave, 'present': wh > 0}


class PayrollCalc(unittest.TestCase):
    def test_basic_month(self):
        days = [day(wh=9.0) for _ in range(18)]                  # 18 full days
        days += [day(wh=0.0), day(wh=0.0)]                        # 2 absent
        days += [day(expected=False, wh=0.0) for _ in range(8)]   # weekends
        r = summarize(days, shift_hours=9.0)
        self.assertEqual((r['expected_days'], r['present_days'], r['absent_days']), (20, 18, 2))
        self.assertEqual(r['deduct_days'], 2.0)

    def test_late_policy_three_lates_one_day(self):
        days = [day(wh=9.0, late=20, is_late=True) for _ in range(7)] + [day(wh=9.0) for _ in range(3)]
        r = summarize(days, shift_hours=9.0, late_per_absent=3)
        self.assertEqual((r['late_count'], r['late_minutes']), (7, 140.0))
        self.assertEqual(r['deduct_days'], 2.0)                   # 7 // 3
        self.assertEqual(summarize(days, 9.0, late_per_absent=0)['deduct_days'], 0.0)

    def test_overtime_and_offday(self):
        days = [day(wh=9.0), day(wh=11.5), day(wh=9.2), day(expected=False, wh=6.0)]
        r = summarize(days, shift_hours=9.0, ot_min_minutes=30)
        self.assertEqual(r['overtime_hours'], 2.5)                # 11.5 counts, 9.2 (12 min) does not
        self.assertEqual(r['offday_hours'], 6.0)
        self.assertEqual(r['worked_hours'], 35.7)

    def test_leave_is_not_absence(self):
        days = [day(wh=9.0), day(expected=False, on_leave=True), day(expected=False, on_leave=True, wh=0.0)]
        r = summarize(days)
        self.assertEqual((r['absent_days'], r['leave_days']), (0, 2))

    def test_early_policy(self):
        days = [day(wh=7.0, early=90, left_early=True) for _ in range(4)]
        r = summarize(days, shift_hours=9.0, late_per_absent=0, early_per_absent=2)
        self.assertEqual((r['early_count'], r['early_minutes'], r['deduct_days']), (4, 360.0, 2.0))


if __name__ == '__main__':
    unittest.main()
