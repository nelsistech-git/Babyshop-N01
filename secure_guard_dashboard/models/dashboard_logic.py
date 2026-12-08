# -*- coding: utf-8 -*-
"""Pure dashboard rules: no Odoo imports, so they are unit-tested in isolation
(``tests/test_dashboard_logic_standalone.py`` runs with plain ``python3``).

Everything the dashboard *decides* without touching the database lives here: how the filters sent
by the browser are validated and turned into a date range, how days are bucketed for a chart, how
an agent's status is derived, which owner actions may be offered for a computer, how a CSV cell is
neutralised, and how durations are shown. The ORM layer (``dashboard.py``) only fetches rows and
applies these rules.
"""
import json
import math
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# --------------------------------------------------------------------------- filters
PRESETS = ('today', 'yesterday', '7d', '30d', 'month', 'custom')
DEFAULT_PRESET = '7d'
MAX_RANGE_DAYS = 92
MAX_CHART_BUCKETS = 31
MAX_TEXT = 120
MAX_FILTER_JSON = 2000
CATEGORIES = ('app_usage', 'domain', 'activity', 'session', 'usb', 'network', 'alert')
PAGE_SIZES = (10, 25, 50, 100)
DEFAULT_PAGE_SIZE = 25
EXPORT_ROW_LIMIT = 50000

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

# Sort keys the computers table accepts -> stored scalar column. Many2one columns are left out on
# purpose: ordering by them would read the other table with the caller's rights.
DEVICE_SORTS = {
    'name': 'name', 'code': 'code', 'status': 'display_status', 'os': 'os',
    'last_active': 'last_connection', 'registered': 'registered_at', 'ip': 'public_ip',
}
DEFAULT_SORT = 'last_active'

# Device-health attention thresholds (percentages).
DISK_FREE_LOW = 15.0
MEMORY_USED_HIGH = 90.0
CPU_LOAD_HIGH = 90.0
EXPIRING_DAYS = 30


def parse_filters_json(text):
    """Query-string JSON -> dict. Anything malformed or oversized is an empty filter set."""
    if not isinstance(text, str) or not text or len(text) > MAX_FILTER_JSON:
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _id(value):
    """A positive integer id or None. Booleans and floats with a fraction are rejected."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    if isinstance(value, str):
        value = value.strip()
        if not value.isdigit():
            return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < 2 ** 31 else None


def _text(value):
    if not isinstance(value, str):
        return None
    cleaned = ' '.join(value.split())[:MAX_TEXT]
    return cleaned or None


clean_id = _id
clean_text = _text


def parse_date(value):
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def resolve_range(preset, today, custom_from=None, custom_to=None):
    """(first_day, last_day), both inclusive, never in the future, never longer than 92 days."""
    if preset == 'today':
        start = end = today
    elif preset == 'yesterday':
        start = end = today - timedelta(days=1)
    elif preset == '30d':
        start, end = today - timedelta(days=29), today
    elif preset == 'month':
        start, end = today.replace(day=1), today
    elif preset == 'custom':
        start, end = parse_date(custom_from), parse_date(custom_to)
        if start is None and end is None:
            start, end = today - timedelta(days=6), today
        else:
            start = start or end
            end = end or start
    else:  # '7d' and anything unknown
        start, end = today - timedelta(days=6), today
    if start > end:
        start, end = end, start
    if end > today:
        end = today
        start = min(start, end)
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        start = end - timedelta(days=MAX_RANGE_DAYS - 1)
    return start, end


def normalize_filters(raw, today):
    """Validate everything the browser sent. Unknown keys are dropped, ids must be positive
    integers, text is trimmed and capped. -> a new dict that is safe to turn into a domain."""
    raw = raw if isinstance(raw, dict) else {}
    preset = raw.get('preset') if raw.get('preset') in PRESETS else DEFAULT_PRESET
    start, end = resolve_range(preset, today, raw.get('date_from'), raw.get('date_to'))
    category = raw.get('category') if raw.get('category') in CATEGORIES else None
    return {
        'preset': preset,
        'date_from': start.isoformat(),
        'date_to': end.isoformat(),
        'employee_id': _id(raw.get('employee_id')),
        'department_id': _id(raw.get('department_id')),
        'office_id': _id(raw.get('office_id')),
        'device_id': _id(raw.get('device_id')),
        'app': _text(raw.get('app')),
        'category': category,
    }


def normalize_table(raw):
    """Paging, sorting and search of the computers table."""
    raw = raw if isinstance(raw, dict) else {}
    size = _id(raw.get('page_size'))
    page = _id(raw.get('page')) or 1
    sort = raw.get('sort') if raw.get('sort') in DEVICE_SORTS else DEFAULT_SORT
    return {
        'page': min(page, 100000),
        'page_size': size if size in PAGE_SIZES else DEFAULT_PAGE_SIZE,
        'sort': sort,
        'desc': bool(raw.get('desc', True)),
        'q': _text(raw.get('q')),
        'status': raw.get('status') if raw.get('status') in (
            'pending', 'approved', 'offline', 'suspended', 'revoked') else None,
    }


def utc_bounds(first_day, last_day, tz_name):
    """Local calendar days -> naive UTC datetimes [start, end) as stored by Odoo."""
    try:
        tz = ZoneInfo(tz_name) if tz_name else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone.utc
    start = datetime.combine(first_day, time.min, tzinfo=tz)
    end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=tz)
    return (start.astimezone(timezone.utc).replace(tzinfo=None),
            end.astimezone(timezone.utc).replace(tzinfo=None))


def make_buckets(first_day, last_day, max_buckets=MAX_CHART_BUCKETS):
    """Split the range into at most ``max_buckets`` consecutive chunks of whole days."""
    days = (last_day - first_day).days + 1
    step = max(1, math.ceil(days / max_buckets))
    buckets, cursor = [], first_day
    while cursor <= last_day:
        stop = min(cursor + timedelta(days=step - 1), last_day)
        buckets.append({'label': cursor.isoformat(), 'from': cursor, 'to': stop})
        cursor = stop + timedelta(days=1)
    return buckets


# --------------------------------------------------------------------------- numbers and text
def pct(part, whole, digits=1):
    return round(100.0 * part / whole, digits) if whole else 0.0


def fmt_duration(seconds):
    seconds = int(seconds or 0)
    if seconds <= 0:
        return '0m'
    if seconds < 60:
        return '<1m'
    hours, minutes = divmod(seconds // 60, 60)
    return '%dh %02dm' % (hours, minutes) if hours else '%dm' % minutes


def top_n(rows, n, other_label='Other'):
    """rows: [{'label', 'value'}] -> the n largest, an 'Other' row for the rest, and each row's
    share of the total. Zero and negative values are ignored."""
    clean = sorted((r for r in rows if r.get('value', 0) > 0), key=lambda r: -r['value'])
    total = sum(r['value'] for r in clean)
    head = [dict(r) for r in clean[:n]]
    rest = sum(r['value'] for r in clean[n:])
    if rest:
        head.append({'label': other_label, 'value': rest, 'other': True})
    for row in head:
        row['share'] = pct(row['value'], total)
    return head


def csv_safe(value):
    """Neutralise spreadsheet formula injection: a text cell that starts with = + - @ (or a
    control character) is prefixed with an apostrophe, as OWASP recommends. Numbers are kept."""
    if value is None or value is False:
        return ''
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if text[:1] in ('=', '+', '-', '@', '\t', '\r', '\n'):
        return "'" + text
    return text


# --------------------------------------------------------------------------- devices
AGENT_STATUS_LABELS = {
    'online': 'Online', 'offline': 'Offline', 'never': 'Never connected',
    'pending': 'Waiting for approval', 'suspended': 'Suspended', 'revoked': 'Revoked',
}


def classify_agent(state, presence, last_connection):
    """-> (key, label): what the agent is doing, derived only from stored facts."""
    if state in ('pending', 'suspended', 'revoked'):
        key = state
    elif presence == 'online':
        key = 'online'
    elif not last_connection:
        key = 'never'
    else:
        key = 'offline'
    return key, AGENT_STATUS_LABELS[key]


# Order in which the table offers actions.
ACTION_ORDER = ('approve', 'reject', 'suspend', 'resume', 'revoke', 'reinstate')


def available_actions(state, is_owner, is_manager, transitions, reason_required):
    """Owner actions to OFFER for a computer in ``state``. The server re-checks every one
    (``secure.guard.device._transition``); this only keeps the interface honest.

    transitions: ``device_logic.TRANSITIONS``; level 'manager' may also be done by an owner."""
    out = []
    for action in ACTION_ORDER:
        sources, _target, level = transitions[action]
        if state not in sources:
            continue
        allowed = is_owner if level == 'owner' else (is_owner or is_manager)
        if allowed:
            out.append({'action': action, 'needs_reason': action in reason_required})
    return out


def health_flags(disk_free, memory_used, cpu_load, pending_reboot, has_sample=True):
    """Short codes for what needs attention on a computer."""
    if not has_sample:
        return ['no_data']
    flags = []
    if disk_free is not None and disk_free < DISK_FREE_LOW:
        flags.append('disk_low')
    if memory_used is not None and memory_used > MEMORY_USED_HIGH:
        flags.append('memory_high')
    if cpu_load is not None and cpu_load > CPU_LOAD_HIGH:
        flags.append('cpu_high')
    if pending_reboot:
        flags.append('reboot_pending')
    return flags


def card_tone(key, value):
    """Colour hint for a KPI card: warning/danger only when there is something to act on."""
    if key == 'pending':
        return 'warning' if value else 'neutral'
    if key == 'alerts':
        return 'danger' if value else 'success'
    if key == 'expired':
        return 'danger' if value else 'neutral'
    if key == 'offline':
        return 'muted'
    if key in ('online', 'licenses', 'sessions'):
        return 'success'
    return 'neutral'


def merge_recent(lists, limit):
    """Merge already-dated event lists, newest first. ``at`` is a sortable string."""
    merged = [row for rows in lists for row in rows]
    merged.sort(key=lambda r: r.get('at') or '', reverse=True)
    return merged[:limit]
