# -*- coding: utf-8 -*-
# sg-allow-ip: private network ranges are rule data, not deployment addresses
"""Pure monitoring rules: no Odoo imports, so they run under plain ``python3`` in tests.

What an agent may report, and what the server accepts, is decided HERE and nowhere else.

* Every category has a closed list of fields. An unknown field rejects the event (it is never
  stored "just in case"): the endpoint must not become a side channel for collecting more than
  was agreed with the employee.
* There is no field that could carry a window title, a URL path or query, a keystroke, a file
  name, a message or an image. Domains are reduced to a host name before they leave the PC and
  are checked again here.
* Timestamps are validated against the server clock; duplicates are decided by ``event_id``.

The same rules are implemented by the Windows (C#) and macOS (Swift) agents and proved equal by
``shared/test-vectors/monitoring-protocol.json`` (generated from this file by
``tools/gen_monitor_vectors.py``).
"""
import ipaddress
import re
from datetime import datetime, timedelta

# --------------------------------------------------------------------------- limits
MAX_BATCH_EVENTS = 200
MAX_EVENT_AGE = timedelta(days=14)      # an offline PC may deliver what it queued
FUTURE_SKEW = timedelta(seconds=300)
MAX_DURATION_SECONDS = 86400

# Policy/event categories this build accepts. 'screenshot' status events (blocked / permission
# missing) are accepted only while screenshots are permitted for the computer (Phase 08); the
# pictures themselves have their own endpoint. 'camera' has no events at all.
EVENT_CATEGORIES = ('app_usage', 'domain', 'activity', 'session', 'usb', 'network', 'alert',
                    'screenshot')

CATEGORY_LABELS = {
    'health': 'Device health',
    'session': 'Computer login, logout, lock and restart',
    'app_usage': 'Application usage',
    'domain': 'Website domains',
    'activity': 'Active and idle time',
    'usb': 'USB devices',
    'network': 'Network connection',
    'alert': 'Security alerts',
    'screenshot': 'Authorised screen capture',
    'camera': 'Camera sessions (each one needs your consent and shows a visible indicator)',
}

ISO_Z = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
EVENT_ID = re.compile(r'^[A-Za-z0-9_-]{16,64}$')
_CTRL = re.compile(r'[\x00-\x1f\x7f]')
_HEX4 = re.compile(r'^[0-9a-f]{4}$')
_LABEL = re.compile(r'^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)$')

BROWSERS = ('chrome', 'edge', 'firefox', 'safari', 'brave', 'opera', 'vivaldi', 'other')
SESSION_KINDS = ('startup', 'shutdown', 'logon', 'logoff', 'lock', 'unlock', 'remote_connect',
                 'remote_disconnect', 'sleep', 'resume')
USB_CLASSES = ('storage', 'hid', 'audio', 'video', 'printer', 'hub', 'wireless', 'other')
NET_KINDS = ('connected', 'disconnected', 'changed')
NET_TYPES = ('ethernet', 'wifi', 'cellular', 'vpn', 'other')
ALERT_CODES = ('disk_critical', 'memory_critical', 'clock_skew', 'usb_storage_connected',
               'policy_rejected', 'queue_overflow', 'agent_restarted')
ALERT_SEVERITIES = ('info', 'warning', 'critical')
INTERNAL_SUFFIXES = ('.local', '.localhost', '.internal', '.lan', '.home', '.corp', '.intranet',
                     '.home.arpa', '.test', '.invalid', '.example')


class EventError(ValueError):
    """A rejected event. ``code`` is a stable machine-readable reason."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


# --------------------------------------------------------------------------- domains
def normalize_domain(host):
    """-> lower-case ASCII host name, or None when it is not a reportable public domain.

    Rejected: IP addresses, single labels, internal suffixes, anything with a port, path,
    credentials, spaces or non-ASCII characters (agents send punycode; they never send Unicode).
    """
    if not isinstance(host, str):
        return None
    host = host.strip().lower().rstrip('.')
    if not host or len(host) > 253 or not host.isascii() or _CTRL.search(host):
        return None
    if any(ch in host for ch in '/\\?#@:[] %'):
        return None
    labels = host.split('.')
    if len(labels) < 2 or not all(_LABEL.match(x) for x in labels):
        return None
    tld = labels[-1]
    if not (tld.startswith('xn--') or (tld.isalpha() and len(tld) >= 2)):
        return None                       # also excludes IPv4 literals (numeric last label)
    if any(('.' + host).endswith(s) for s in INTERNAL_SUFFIXES):
        return None
    return host


def extract_domain(url):
    """The ONLY thing that may be taken from a browser-history URL: its host name.

    ``http``/``https`` only. Path, query, fragment, credentials and port are discarded here, in
    memory, before anything is queued or logged."""
    if not isinstance(url, str) or len(url) > 8192:
        return None
    m = re.match(r'^(https?)://([^/?#]*)', url.strip(), re.IGNORECASE)
    if not m:
        return None
    authority = m.group(2)
    if '@' in authority:
        authority = authority.rsplit('@', 1)[1]
    if authority.startswith('['):
        return None                       # IPv6 literal
    host = authority.split(':', 1)[0]
    return normalize_domain(host)


def normalize_exclusions(items):
    out = []
    for item in items or ():
        d = normalize_domain(item)
        if d and d not in out:
            out.append(d)
    return sorted(out)[:200]


def is_excluded(domain, exclusions):
    """Suffix match on label boundaries: 'bank.example.com' is excluded by 'example.com'."""
    return any(domain == e or domain.endswith('.' + e) for e in exclusions or ())


def parse_exclusion_text(text):
    """Owner-entered text (one domain per line or comma separated) -> (valid list, invalid list)."""
    good, bad = [], []
    for token in re.split(r'[\s,;]+', text or ''):
        if not token:
            continue
        d = normalize_domain(token)
        (good if d else bad).append(d or token)
    return normalize_exclusions(good), bad


# --------------------------------------------------------------------------- field validators
def _text(maxlen, optional=False, forbid_paths=False):
    def check(v):
        if not isinstance(v, str) or _CTRL.search(v) or len(v.strip()) > maxlen \
                or (not v.strip() and not optional):
            raise ValueError
        v = v.strip()
        if forbid_paths and any(ch in v for ch in '/\\:'):
            raise ValueError
        return v
    return check


def _enum(values):
    def check(v):
        if v not in values:
            raise ValueError
        return v
    return check


def _int(lo, hi):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError
        return v
    return check


def _bool(v):
    if not isinstance(v, bool):
        raise ValueError
    return v


def _hex4(v):
    if not isinstance(v, str) or not _HEX4.match(v):
        raise ValueError
    return v


_LOCAL_NETS = tuple(ipaddress.ip_network(n) for n in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10',
    'fc00::/7', 'fe80::/10'))


def _local_ip(v):
    """The machine's own LAN address: RFC 1918, link-local, carrier-grade NAT or IPv6 ULA/link-
    local. A public, loopback or unspecified address is refused. (Agents send IPv4 only.)"""
    if not isinstance(v, str) or len(v) > 45:
        raise ValueError
    ip = ipaddress.ip_address(v)          # ValueError when malformed
    if ip.version == 4 and v != str(ip):
        raise ValueError                   # no leading zeros / odd spellings
    if not any(ip in net for net in _LOCAL_NETS if net.version == ip.version):
        raise ValueError
    return str(ip)


def _domain(v):
    d = normalize_domain(v)
    if not d:
        raise ValueError
    return d


# category -> {field: (validator, required)}.  Nothing else is accepted.
SCHEMAS = {
    'app_usage': {
        'process_name': (_text(128, forbid_paths=True), True),   # executable name, never a path
        'app_name': (_text(128, optional=True), False),          # product name, never a window title
        'duration_seconds': (_int(1, MAX_DURATION_SECONDS), True),
        'is_browser': (_bool, False),
    },
    'domain': {
        'domain': (_domain, True),
        'browser': (_enum(BROWSERS), True),
        'visit_count': (_int(1, 100000), False),
    },
    'activity': {
        'state': (_enum(('active', 'idle')), True),
        'duration_seconds': (_int(1, MAX_DURATION_SECONDS), True),
    },
    'session': {
        'kind': (_enum(SESSION_KINDS), True),
        'account': (_text(128, optional=True), False),
    },
    'usb': {
        'action': (_enum(('connected', 'disconnected')), True),
        'vendor_id': (_hex4, True),
        'product_id': (_hex4, True),
        'device_class': (_enum(USB_CLASSES), True),
        'name': (_text(128, optional=True), False),
    },
    'network': {
        'kind': (_enum(NET_KINDS), True),
        'interface_type': (_enum(NET_TYPES), True),
        'local_ip': (_local_ip, False),
    },
    'alert': {
        'code': (_enum(ALERT_CODES), True),
        'severity': (_enum(ALERT_SEVERITIES), True),
        'message': (_text(200, optional=True), False),
    },
    'screenshot': {                        # status of a capture attempt; the picture has its own endpoint
        'trigger': (_enum(('scheduled', 'owner_request')), True),
        'result': (_enum(('captured', 'blocked', 'permission_missing')), True),
        'bytes': (_int(0, 20 * 1024 * 1024), False),
    },
}
INTERVAL_CATEGORIES = ('app_usage', 'activity')   # occurred_at = start, duration_seconds = length


def parse_time(value):
    if not isinstance(value, str) or not ISO_Z.match(value):
        raise EventError('bad_time')
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        raise EventError('bad_time') from None


def validate_event(raw, now, enabled):
    """Validate ONE event.

    ``enabled``: {category: options-dict} for the categories this device may report now (taken
    from the device's current permissions - the caller never trusts the agent's own claim).
    -> {'event_id', 'category', 'occurred_at' (datetime), 'data' (clean dict)}.
    Raises EventError(code) with one of: malformed, bad_event_id, unknown_category,
    category_disabled, bad_time, future, too_old, unknown_field:<f>, bad_field:<f>,
    missing_field:<f>, excluded.
    """
    if not isinstance(raw, dict):
        raise EventError('malformed')
    extra = set(raw) - {'event_id', 'category', 'occurred_at', 'data'}
    if extra:
        raise EventError('malformed')
    eid = raw.get('event_id')
    if not isinstance(eid, str) or not EVENT_ID.match(eid):
        raise EventError('bad_event_id')
    category = raw.get('category')
    if category not in SCHEMAS:
        raise EventError('unknown_category')
    if category not in enabled:
        raise EventError('category_disabled')
    occurred = parse_time(raw.get('occurred_at'))
    data = raw.get('data')
    if not isinstance(data, dict):
        raise EventError('malformed')
    schema = SCHEMAS[category]
    for key in sorted(data):
        if key not in schema:
            raise EventError('unknown_field:%s' % str(key)[:32])
    clean = {}
    for key, (check, required) in schema.items():
        if key not in data or data[key] is None:
            if required:
                raise EventError('missing_field:%s' % key)
            continue
        try:
            clean[key] = check(data[key])
        except (ValueError, TypeError):
            raise EventError('bad_field:%s' % key) from None
    end = occurred + timedelta(seconds=clean.get('duration_seconds', 0))
    if end > now + FUTURE_SKEW:
        raise EventError('future')
    if occurred < now - MAX_EVENT_AGE:
        raise EventError('too_old')
    if category == 'domain' and is_excluded(clean['domain'], (enabled[category] or {}).get('exclude')):
        raise EventError('excluded')
    if category == 'domain':
        clean.setdefault('visit_count', 1)
    return {'event_id': eid, 'category': category, 'occurred_at': occurred, 'data': clean}


def validate_batch(body):
    """Shape check of the request body -> (batch_id or None, [events]). Raises ValueError with
    a message that is safe to return to the agent."""
    if not isinstance(body, dict):
        raise ValueError('body must be an object')
    extra = set(body) - {'batch_id', 'events'}
    if extra:
        raise ValueError('unexpected field(s): %s' % ', '.join(sorted(str(x)[:32] for x in extra)))
    batch_id = body.get('batch_id')
    if batch_id is not None and (not isinstance(batch_id, str) or not EVENT_ID.match(batch_id)):
        raise ValueError('batch_id is not valid')
    events = body.get('events')
    if not isinstance(events, list) or not events:
        raise ValueError('events must be a non-empty list')
    if len(events) > MAX_BATCH_EVENTS:
        raise ValueError('at most %d events per batch' % MAX_BATCH_EVENTS)
    return batch_id, events


# --------------------------------------------------------------------------- permissions
def enabled_categories(toggles, state, notice_ok):
    """Which categories a device may report, from its owner-set toggles.

    ``toggles``: {category: bool}.  Nothing is enabled unless the computer is approved; the
    Phase 07 categories additionally need a published notice (the employee must be told)."""
    if state != 'approved':
        return ()
    out = []
    for cat, on in toggles.items():
        if not on or cat not in CATEGORY_LABELS:
            continue
        if cat != 'health' and not notice_ok:
            continue
        out.append(cat)
    return tuple(sorted(out))


def notice_gate(required, policy_notice_version, acked_version):
    """True when the Phase 07 categories may collect: the employee acknowledged the notice
    version in force (or the company does not require acknowledgement)."""
    if not policy_notice_version:
        return False
    return (not required) or (acked_version or 0) >= policy_notice_version


def summarize_results(results):
    out = {'accepted': 0, 'duplicate': 0, 'rejected': 0}
    for r in results:
        out[r['status']] += 1
    return out
