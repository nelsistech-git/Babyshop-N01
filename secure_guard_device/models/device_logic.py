# -*- coding: utf-8 -*-
"""Pure device-registration rules: no Odoo imports, so they are unit-tested in isolation
(``tests/test_device_logic_standalone.py`` runs with plain ``python3``).

Everything the Odoo models and the REST service decide - which owner action is allowed in
which state, how the shown status is derived, what a signed policy contains, which release
is offered, how a public IP maps to an office, what a health sample may contain - is here.
"""
import re
from datetime import datetime, timedelta

# --------------------------------------------------------------------------- states
STATES = [('pending', 'Pending'), ('approved', 'Approved'), ('suspended', 'Suspended'),
          ('revoked', 'Revoked')]
# Shown status: the stored state plus "offline" for an approved device that stopped checking in.
DISPLAY_STATUSES = STATES + [('offline', 'Offline')]

# action -> (allowed source states, target state, required level)
#   level 'manager' may reduce what a device is allowed to do;
#   level 'owner' is required to grant or restore data collection and to end a device.
TRANSITIONS = {
    'approve': ({'pending'}, 'approved', 'owner'),
    'reject': ({'pending'}, 'revoked', 'owner'),
    'suspend': ({'approved'}, 'suspended', 'manager'),
    'resume': ({'suspended'}, 'approved', 'owner'),
    'revoke': ({'pending', 'approved', 'suspended'}, 'revoked', 'owner'),
    'reinstate': ({'revoked'}, 'pending', 'owner'),
}
REASON_REQUIRED = {'reject', 'suspend', 'revoke'}


class TransitionError(Exception):
    """The requested owner action is not possible from the device's current state."""


def check_transition(action, state):
    """-> (target_state, required_level) or raise TransitionError."""
    try:
        sources, target, level = TRANSITIONS[action]
    except KeyError:
        raise TransitionError('unknown action') from None
    if state not in sources:
        raise TransitionError('%s is not possible while the device is %s' % (action, state))
    return target, level


def display_status(state, presence):
    if state == 'approved' and presence != 'online':
        return 'offline'
    return state


def is_stale(last_connection, now, threshold_seconds):
    """True when a device has not connected for longer than the threshold (or never)."""
    return last_connection is None or (now - last_connection).total_seconds() > threshold_seconds


# --------------------------------------------------------------------------- data collection gate
# Endpoints that carry monitoring/health data. A device may use them ONLY when approved.
DATA_ENDPOINTS = frozenset({'heartbeat', 'health', 'policy', 'policy_ack', 'notice', 'notice_ack',
                            'events'})


def may_send_data(state):
    return state == 'approved'


# --------------------------------------------------------------------------- policy
POLICY_CATEGORIES = ('health', 'session', 'app_usage', 'domain', 'activity', 'usb', 'network',
                     'alert', 'screenshot', 'camera')
# Categories an agent build can act on. Everything else is delivered as disabled and is ignored
# by the agent even if a future/forged policy said otherwise.
#   Phase 06: health.   Phase 07: session, app_usage, domain, activity, usb, network, alert.
#   Phase 08: screenshot (scheduled screen capture, disclosed) and camera (the PERMISSION to ask
#   the employee for a visible, consented session; it never means "camera on").
SUPPORTED_CATEGORIES = frozenset({'health', 'session', 'app_usage', 'domain', 'activity', 'usb',
                                  'network', 'alert', 'screenshot', 'camera'})
PHASE6_CATEGORIES = frozenset({'health'})        # kept for older callers
MIN_INTERVAL = 30
# Extra, validated options a category may carry in the signed policy (Phase 08). The values are
# produced by secure_guard_capture.models.capture_logic and clamped there; they are only copied here.
OPTION_KEYS = {
    'screenshot': ('max_dimension', 'jpeg_quality', 'skip_processes'),
    'camera': ('max_session_seconds',),
}
CATEGORY_MIN_INTERVAL = {'screenshot': 60}


def build_policy_body(tenant, device_id, version, now, validity_hours, heartbeat_seconds,
                      health_interval_seconds, enabled_categories=('health',),
                      category_options=None, notice_version=None, notice_ack_required=None,
                      retention_days=None):
    """The unsigned policy document (shape: shared/schemas/policy.schema.json).

    ``category_options``: {category: {'interval_seconds': n, 'exclude': [...], ...}} for the
    Phase 07 categories. Only SUPPORTED_CATEGORIES can ever be enabled."""
    options = category_options or {}
    cats = {}
    for name in POLICY_CATEGORIES:
        on = name in enabled_categories and name in SUPPORTED_CATEGORIES
        cat = {'enabled': on}
        if on:
            if name == 'health':
                cat['interval_seconds'] = max(MIN_INTERVAL, int(health_interval_seconds))
            else:
                opt = options.get(name) or {}
                if opt.get('interval_seconds'):
                    cat['interval_seconds'] = max(CATEGORY_MIN_INTERVAL.get(name, MIN_INTERVAL),
                                                  int(opt['interval_seconds']))
                for key in OPTION_KEYS.get(name, ()):
                    if opt.get(key) is not None:
                        val = opt[key]
                        cat[key] = sorted(set(val))[:50] if isinstance(val, (list, tuple, set)) else int(val)
                if opt.get('idle_threshold_seconds'):
                    cat['idle_threshold_seconds'] = max(30, int(opt['idle_threshold_seconds']))
                if opt.get('exclude'):
                    cat['exclude'] = sorted(set(opt['exclude']))[:200]
        cats[name] = cat
    body = {
        'tenant': tenant,
        'device_id': device_id,
        'version': int(version),
        'not_before': iso(now - timedelta(minutes=5)),
        'not_after': iso(now + timedelta(hours=validity_hours)),
        'heartbeat_seconds': max(MIN_INTERVAL, int(heartbeat_seconds)),
        'require_vpn_for_erp': False,
        'categories': cats,
    }
    if notice_version:
        body['notice_version'] = int(notice_version)
        body['notice_ack_required'] = bool(notice_ack_required)
    if retention_days:
        body['retention_days'] = int(retention_days)
    return body


def policy_content(body):
    """The part of a policy that decides its version: everything except the validity window.
    A new signature over the same content keeps the same version."""
    return {k: v for k, v in body.items() if k not in ('not_before', 'not_after', 'version')}


def iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def policy_needs_resign(not_after_iso, now, validity_hours):
    """Re-sign when less than half of the validity window is left."""
    left = datetime.strptime(not_after_iso, '%Y-%m-%dT%H:%M:%SZ') - now
    return left < timedelta(hours=validity_hours) / 2


# --------------------------------------------------------------------------- versions / releases
VERSION_RE = re.compile(r'^(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})$')
PLATFORMS = ('windows', 'macos')
CHANNELS = ('stable', 'beta')


def parse_version(text):
    m = VERSION_RE.match(text or '')
    if not m:
        raise ValueError('not a version: %r' % (text,))
    return tuple(int(x) for x in m.groups())


def select_release(releases, platform, current, channel='stable'):
    """Newest published release strictly newer than ``current``.

    ``releases``: iterable of dicts with platform, channel, version, state.
    A malformed row is skipped rather than failing the whole check.
    Returns (release or None, mandatory) - mandatory when ``current`` is below the release's
    ``min_version``.
    """
    try:
        cur = parse_version(current)
    except ValueError:
        cur = (0, 0, 0)
    best, best_v = None, cur
    for rel in releases:
        if rel.get('state') != 'published' or rel.get('platform') != platform \
                or rel.get('channel') != channel:
            continue
        try:
            v = parse_version(rel['version'])
        except (ValueError, KeyError):
            continue
        if v > best_v:
            best, best_v = rel, v
    if not best:
        return None, False
    try:
        mandatory = bool(best.get('mandatory')) or (
            bool(best.get('min_version')) and cur < parse_version(best['min_version']))
    except ValueError:
        mandatory = bool(best.get('mandatory'))
    return best, mandatory


def release_body(tenant, rel, now):
    """Unsigned release metadata that the agent verifies, then checks the file against."""
    return {
        'tenant': tenant, 'platform': rel['platform'], 'version': rel['version'],
        'channel': rel['channel'], 'sha256': rel['sha256'], 'size': int(rel['size']),
        'download_path': '/agent/updates/download/%d' % rel['id'],
        'min_version': rel.get('min_version') or '0.0.0', 'mandatory': bool(rel.get('mandatory')),
        'issued_at': iso(now),
    }


# --------------------------------------------------------------------------- health sample
class HealthError(ValueError):
    pass


_HEALTH_NUM = {
    'uptime_seconds': (0, 10 * 365 * 86400, int),
    'disk_free_percent': (0, 100, float),
    'memory_used_percent': (0, 100, float),
    'cpu_load_percent': (0, 100, float),
}
_HEALTH_ALLOWED = set(_HEALTH_NUM) | {'collected_at', 'os_version', 'agent_version',
                                      'pending_reboot'}
ISO_Z = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')


def sanitize_health(body, now, max_age_seconds=86400, max_future_seconds=300):
    """Validate one device-health sample. Unknown keys are REJECTED (not silently stored):
    the endpoint must never become a side channel for collecting more than was agreed.
    -> dict of clean values."""
    if not isinstance(body, dict):
        raise HealthError('body must be an object')
    extra = set(body) - _HEALTH_ALLOWED
    if extra:
        raise HealthError('unexpected field(s): %s' % ', '.join(sorted(extra)))
    out = {}
    for key, (lo, hi, kind) in _HEALTH_NUM.items():
        if key not in body or body[key] is None:
            continue
        v = body[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise HealthError('%s must be a number' % key)
        if v != v or v in (float('inf'), float('-inf')) or not lo <= v <= hi:
            raise HealthError('%s is out of range' % key)
        out[key] = int(v) if kind is int else round(float(v), 1)
    for key, maxlen in (('os_version', 64), ('agent_version', 32)):
        if key in body and body[key] is not None:
            v = body[key]
            if not isinstance(v, str) or len(v) > maxlen or any(ord(c) < 32 for c in v):
                raise HealthError('%s is not valid' % key)
            out[key] = v.strip()
    if 'pending_reboot' in body and body['pending_reboot'] is not None:
        if not isinstance(body['pending_reboot'], bool):
            raise HealthError('pending_reboot must be true or false')
        out['pending_reboot'] = body['pending_reboot']
    ts = body.get('collected_at')
    if not isinstance(ts, str) or not ISO_Z.match(ts):
        raise HealthError('collected_at must be an ISO-8601 UTC time')
    at = datetime.strptime(ts, '%Y-%m-%dT%H:%M:%SZ')
    if at > now + timedelta(seconds=max_future_seconds) or at < now - timedelta(
            seconds=max_age_seconds):
        raise HealthError('collected_at is outside the accepted window')
    out['collected_at'] = at
    if 'agent_version' in out and not VERSION_RE.match(out['agent_version']):
        raise HealthError('agent_version is not valid')
    return out


# --------------------------------------------------------------------------- descriptive fields
_CTRL = re.compile(r'[\x00-\x1f\x7f]')


def clean_text(value, maxlen):
    """Device-supplied text (name, OS) is untrusted: strip control characters, cap length.
    Returns None when the value is unusable."""
    if not isinstance(value, str):
        return None
    value = _CTRL.sub('', value).strip()
    if not value or len(value) > maxlen:
        return None
    return value
