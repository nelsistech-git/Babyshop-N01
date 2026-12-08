# -*- coding: utf-8 -*-
"""Runs WITHOUT Odoo:  python3 -I odoo-addons/secure_guard_dashboard/tests/test_dashboard_logic_standalone.py

Covers the pure dashboard rules: filter validation, date ranges and time zones, chart buckets,
agent status, which owner actions are offered (checked against the real device transition table),
CSV formula-injection protection and number formatting."""
import importlib.util
import pathlib
import unittest
from datetime import date, datetime

HERE = pathlib.Path(__file__).resolve()
ADDONS = HERE.parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dl = _load('dashboard_logic', ADDONS / 'secure_guard_dashboard/models/dashboard_logic.py')
dev = _load('device_logic', ADDONS / 'secure_guard_device/models/device_logic.py')
TODAY = date(2026, 11, 28)


class FilterTests(unittest.TestCase):
    def test_defaults(self):
        f = dl.normalize_filters({}, TODAY)
        self.assertEqual(f['preset'], '7d')
        self.assertEqual((f['date_from'], f['date_to']), ('2026-11-22', '2026-11-28'))
        for k in ('employee_id', 'department_id', 'office_id', 'device_id', 'app', 'category'):
            self.assertIsNone(f[k])

    def test_garbage_is_ignored(self):
        for raw in (None, 'x', [], 5, {'preset': {'a': 1}}, {'preset': 'forever'}):
            f = dl.normalize_filters(raw, TODAY)
            self.assertEqual(f['preset'], '7d')

    def test_unknown_keys_dropped(self):
        f = dl.normalize_filters({'domain': "[('id','>',0)]", 'company_id': 1, 'sudo': True}, TODAY)
        self.assertEqual(set(f), {'preset', 'date_from', 'date_to', 'employee_id', 'department_id',
                                  'office_id', 'device_id', 'app', 'category'})

    def test_ids_must_be_positive_integers(self):
        good = dl.normalize_filters({'employee_id': 7, 'office_id': '12', 'device_id': 3.0}, TODAY)
        self.assertEqual((good['employee_id'], good['office_id'], good['device_id']), (7, 12, 3))
        for bad in (0, -1, True, False, 1.5, '1 OR 1=1', '1; drop', [1], {'a': 1}, 2 ** 40, '', None):
            self.assertIsNone(dl.normalize_filters({'employee_id': bad}, TODAY)['employee_id'], bad)

    def test_text_trimmed_and_capped(self):
        f = dl.normalize_filters({'app': '  chrome   exe  ' + 'x' * 500}, TODAY)
        self.assertTrue(f['app'].startswith('chrome exe xxx'))
        self.assertEqual(len(f['app']), dl.MAX_TEXT)
        self.assertIsNone(dl.normalize_filters({'app': '   '}, TODAY)['app'])
        self.assertIsNone(dl.normalize_filters({'app': 5}, TODAY)['app'])

    def test_category_whitelist(self):
        self.assertEqual(dl.normalize_filters({'category': 'usb'}, TODAY)['category'], 'usb')
        self.assertIsNone(dl.normalize_filters({'category': 'screenshot'}, TODAY)['category'])
        self.assertIsNone(dl.normalize_filters({'category': 'x'}, TODAY)['category'])

    def test_json_parser(self):
        self.assertEqual(dl.parse_filters_json('{"a": 1}'), {'a': 1})
        for bad in ('', '[1]', 'nope', None, 5, '{' * 10, '{"a":"' + 'x' * 3000 + '"}'):
            self.assertEqual(dl.parse_filters_json(bad), {})


class RangeTests(unittest.TestCase):
    def r(self, preset, a=None, b=None):
        s, e = dl.resolve_range(preset, TODAY, a, b)
        return s.isoformat(), e.isoformat()

    def test_presets(self):
        self.assertEqual(self.r('today'), ('2026-11-28', '2026-11-28'))
        self.assertEqual(self.r('yesterday'), ('2026-11-27', '2026-11-27'))
        self.assertEqual(self.r('7d'), ('2026-11-22', '2026-11-28'))
        self.assertEqual(self.r('30d'), ('2026-10-30', '2026-11-28'))
        self.assertEqual(self.r('month'), ('2026-11-01', '2026-11-28'))

    def test_custom(self):
        self.assertEqual(self.r('custom', '2026-11-01', '2026-11-10'), ('2026-11-01', '2026-11-10'))
        self.assertEqual(self.r('custom', '2026-11-10', '2026-11-01'), ('2026-11-01', '2026-11-10'))
        self.assertEqual(self.r('custom', '2026-11-05', None), ('2026-11-05', '2026-11-05'))
        self.assertEqual(self.r('custom', 'bad', 'worse'), ('2026-11-22', '2026-11-28'))
        self.assertEqual(self.r('custom', '2026-02-30', '2026-11-10'), ('2026-11-10', '2026-11-10'))

    def test_future_is_clamped(self):
        self.assertEqual(self.r('custom', '2026-12-01', '2026-12-31'), ('2026-11-28', '2026-11-28'))
        self.assertEqual(self.r('custom', '2026-11-20', '2027-01-01'), ('2026-11-20', '2026-11-28'))

    def test_length_is_capped(self):
        s, e = dl.resolve_range('custom', TODAY, '2020-01-01', '2026-11-28')
        self.assertEqual((e - s).days + 1, dl.MAX_RANGE_DAYS)
        self.assertEqual(e, TODAY)

    def test_date_parser_is_strict(self):
        self.assertIsNone(dl.parse_date('20261128'))
        self.assertIsNone(dl.parse_date('2026-1-1'))
        self.assertIsNone(dl.parse_date(20261128))
        self.assertEqual(dl.parse_date('2026-11-28'), TODAY)


class TimeZoneTests(unittest.TestCase):
    def test_dhaka_is_utc_plus_six(self):
        s, e = dl.utc_bounds(date(2026, 11, 28), date(2026, 11, 28), 'Asia/Dhaka')
        self.assertEqual(s, datetime(2026, 11, 27, 18, 0))
        self.assertEqual(e, datetime(2026, 11, 28, 18, 0))

    def test_utc_and_unknown_zone(self):
        for tz in (None, '', 'UTC', 'Not/AZone'):
            s, e = dl.utc_bounds(date(2026, 11, 28), date(2026, 11, 29), tz)
            self.assertEqual((s, e), (datetime(2026, 11, 28), datetime(2026, 11, 30)))

    def test_dst_day_is_23_hours_long(self):
        s, e = dl.utc_bounds(date(2026, 3, 8), date(2026, 3, 8), 'America/New_York')
        self.assertEqual((e - s).total_seconds(), 23 * 3600)


class BucketTests(unittest.TestCase):
    def test_one_per_day_when_short(self):
        b = dl.make_buckets(date(2026, 11, 22), date(2026, 11, 28))
        self.assertEqual(len(b), 7)
        self.assertEqual(b[0]['label'], '2026-11-22')
        self.assertTrue(all(x['from'] == x['to'] for x in b))

    def test_long_ranges_are_chunked_and_contiguous(self):
        first, last = date(2026, 8, 29), date(2026, 11, 28)     # 92 days
        b = dl.make_buckets(first, last)
        self.assertLessEqual(len(b), dl.MAX_CHART_BUCKETS)
        self.assertEqual(b[0]['from'], first)
        self.assertEqual(b[-1]['to'], last)
        for prev, nxt in zip(b, b[1:]):
            self.assertEqual((nxt['from'] - prev['to']).days, 1)

    def test_single_day(self):
        self.assertEqual(len(dl.make_buckets(TODAY, TODAY)), 1)


class NumberTests(unittest.TestCase):
    def test_duration(self):
        self.assertEqual(dl.fmt_duration(0), '0m')
        self.assertEqual(dl.fmt_duration(None), '0m')
        self.assertEqual(dl.fmt_duration(-5), '0m')
        self.assertEqual(dl.fmt_duration(30), '<1m')
        self.assertEqual(dl.fmt_duration(60), '1m')
        self.assertEqual(dl.fmt_duration(3600), '1h 00m')
        self.assertEqual(dl.fmt_duration(3600 * 8 + 65 * 60), '9h 05m')

    def test_pct(self):
        self.assertEqual(dl.pct(1, 0), 0.0)
        self.assertEqual(dl.pct(1, 3), 33.3)
        self.assertEqual(dl.pct(5, 5), 100.0)

    def test_top_n(self):
        rows = [{'label': c, 'value': v} for c, v in
                (('a', 50), ('b', 30), ('c', 10), ('d', 5), ('e', 5), ('z', 0), ('neg', -4))]
        t = dl.top_n(rows, 3)
        self.assertEqual([r['label'] for r in t], ['a', 'b', 'c', 'Other'])
        self.assertEqual(t[-1]['value'], 10)
        self.assertEqual(round(sum(r['share'] for r in t)), 100)
        self.assertEqual(dl.top_n([], 3), [])
        self.assertEqual(len(dl.top_n(rows[:2], 5)), 2)


class CsvTests(unittest.TestCase):
    def test_formula_injection(self):
        for evil in ('=HYPERLINK("http://x")', '+1+1', '-2+3', '@SUM(A1)', '\t=1', '\r=1'):
            out = dl.csv_safe(evil)
            self.assertTrue(out.startswith("'"), evil)
        self.assertEqual(dl.csv_safe('chrome.exe'), 'chrome.exe')
        self.assertEqual(dl.csv_safe(None), '')
        self.assertEqual(dl.csv_safe(False), '')
        self.assertEqual(dl.csv_safe(12), 12)
        self.assertEqual(dl.csv_safe(-3.5), -3.5)          # numbers are not text


class DeviceTests(unittest.TestCase):
    def test_agent_status(self):
        c = dl.classify_agent
        self.assertEqual(c('approved', 'online', '2026-11-28 01:00:00')[0], 'online')
        self.assertEqual(c('approved', 'offline', '2026-11-28 01:00:00')[0], 'offline')
        self.assertEqual(c('approved', 'offline', None)[0], 'never')
        self.assertEqual(c('pending', 'online', None)[0], 'pending')
        self.assertEqual(c('suspended', 'online', 'x')[0], 'suspended')
        self.assertEqual(c('revoked', 'online', 'x')[0], 'revoked')
        # a revoked computer is never shown as online even if the flag is stale
        self.assertEqual(c('revoked', 'online', 'x')[1], 'Revoked')

    def actions(self, state, owner, manager):
        return [a['action'] for a in dl.available_actions(
            state, owner, manager, dev.TRANSITIONS, dev.REASON_REQUIRED)]

    def test_owner_actions_by_state(self):
        self.assertEqual(self.actions('pending', True, True), ['approve', 'reject', 'revoke'])
        self.assertEqual(self.actions('approved', True, True), ['suspend', 'revoke'])
        self.assertEqual(self.actions('suspended', True, True), ['resume', 'revoke'])
        self.assertEqual(self.actions('revoked', True, True), ['reinstate'])

    def test_manager_can_only_reduce(self):
        self.assertEqual(self.actions('pending', False, True), [])
        self.assertEqual(self.actions('approved', False, True), ['suspend'])
        self.assertEqual(self.actions('suspended', False, True), [])
        self.assertEqual(self.actions('revoked', False, True), [])

    def test_viewer_gets_nothing(self):
        for state in ('pending', 'approved', 'suspended', 'revoked'):
            self.assertEqual(self.actions(state, False, False), [])

    def test_every_offered_action_is_a_real_transition(self):
        for state in dev.TRANSITIONS['approve'][0] | dev.TRANSITIONS['revoke'][0] | {'revoked'}:
            for a in dl.available_actions(state, True, True, dev.TRANSITIONS, dev.REASON_REQUIRED):
                dev.check_transition(a['action'], state)        # raises if not allowed

    def test_reason_flag_matches_server(self):
        for a in dl.available_actions('pending', True, True, dev.TRANSITIONS, dev.REASON_REQUIRED):
            self.assertEqual(a['needs_reason'], a['action'] in dev.REASON_REQUIRED)
        self.assertEqual(set(dl.ACTION_ORDER), set(dev.TRANSITIONS))

    def test_sort_whitelist_has_only_scalars(self):
        self.assertNotIn('employee', dl.DEVICE_SORTS)
        t = dl.normalize_table({'sort': 'employee_id; drop table', 'page_size': 7, 'page': '-3'})
        self.assertEqual((t['sort'], t['page_size'], t['page']), ('last_active', 25, 1))
        t = dl.normalize_table({'sort': 'name', 'page_size': 50, 'page': 4, 'desc': False,
                                'status': 'offline', 'q': ' pc  01 '})
        self.assertEqual((t['sort'], t['page_size'], t['page'], t['desc'], t['status'], t['q']),
                         ('name', 50, 4, False, 'offline', 'pc 01'))
        self.assertIsNone(dl.normalize_table({'status': 'online'})['status'])


class HealthTests(unittest.TestCase):
    def test_flags(self):
        self.assertEqual(dl.health_flags(50, 40, 10, False), [])
        self.assertEqual(dl.health_flags(10, 95, 99, True),
                         ['disk_low', 'memory_high', 'cpu_high', 'reboot_pending'])
        self.assertEqual(dl.health_flags(15.0, 90.0, 90.0, False), [])   # boundaries are OK
        self.assertEqual(dl.health_flags(None, None, None, False, has_sample=False), ['no_data'])

    def test_tone_and_merge(self):
        self.assertEqual(dl.card_tone('pending', 0), 'neutral')
        self.assertEqual(dl.card_tone('pending', 2), 'warning')
        self.assertEqual(dl.card_tone('alerts', 0), 'success')
        self.assertEqual(dl.card_tone('alerts', 1), 'danger')
        m = dl.merge_recent([[{'at': '2026-11-28 02:00:00', 'k': 1}],
                             [{'at': '2026-11-28 03:00:00', 'k': 2}, {'at': None, 'k': 3}]], 2)
        self.assertEqual([r['k'] for r in m], [2, 1])


if __name__ == '__main__':
    unittest.main(verbosity=1)
