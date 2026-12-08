# -*- coding: utf-8 -*-
"""Phase 10 rules. Pure Python (no Odoo imports) so they are unit-tested standalone.

Covers: server-origin normalisation, the signed *server identity* document, the client-side
binding decision (mirrored in browser/src/security/server-binding.js, C# and Swift), connection
history folding, static-egress verification and diagnostics roll-up.

Nothing here changes, hides or fakes an IP address. Egress checks only COMPARE the address the
server observed with the addresses a company declared for its own VPN gateway.
"""
import ipaddress
import re
from urllib.parse import urlsplit

try:                                    # inside Odoo
    from odoo.addons.secure_guard_network.models import office_logic
except ImportError:                     # standalone test run
    import importlib.util
    import pathlib
    _p = pathlib.Path(__file__).resolve().parents[2] / 'secure_guard_network/models/office_logic.py'
    _spec = importlib.util.spec_from_file_location('sg_office_logic', _p)
    office_logic = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(office_logic)

IDENTITY_TYPE = 'server_identity'
IDENTITY_VERSION = 1
# Freshness = the signed echoed nonce. issued_at is informational (clock skew is only diagnosed).
NONCE_RE = re.compile(r'^[A-Za-z0-9_-]{16,64}$')
DEPLOYMENT_ID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
_LOOPBACK = {'localhost', '127.0.0.1', '[::1]'}
MAX_ALLOWED_ORIGINS = 8


# ----------------------------------------------------------------------------- origins
def normalize_origin(url, allow_loopback_http=False):
    """'HTTPS://ERP.Example.com:443' -> 'https://erp.example.com'.

    https only (http on loopback when allowed, development only); no credentials; no path beyond
    '/', no query/fragment; default port dropped; host lower-cased and IDNA-encoded so look-alike
    unicode hosts compare by their real (punycode) name. Raises ValueError otherwise."""
    if not isinstance(url, str) or not url.strip() or len(url) > 300:
        raise ValueError('Server address is empty or too long.')
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError('Server address is not a valid URL.') from None
    scheme = (parts.scheme or '').lower()
    if scheme not in ('https', 'http') or not host:
        raise ValueError('Server address must be a full https:// URL.')
    if parts.username is not None or parts.password is not None:
        raise ValueError('Server address must not contain credentials.')
    if parts.query or parts.fragment or parts.path not in ('', '/'):
        raise ValueError('Server address must be the site root only (no path, query or fragment).')
    try:
        host = host.encode('idna').decode('ascii').lower()
    except UnicodeError:
        raise ValueError('Server host name is not valid.') from None
    shown = '[%s]' % host if ':' in host else host
    if scheme == 'http' and not (allow_loopback_http and shown in _LOOPBACK):
        raise ValueError('Server address must use HTTPS.')
    default = 443 if scheme == 'https' else 80
    return '%s://%s%s' % (scheme, shown, '' if port in (None, default) else ':%d' % port)


def parse_origins(text, allow_loopback_http=False):
    """Several origins, one per line / comma. -> (origins, bad). Order kept, duplicates dropped."""
    out, bad = [], []
    for raw in re.split(r'[\n,;]+', text or ''):
        raw = raw.strip()
        if not raw or raw.startswith('#'):
            continue
        try:
            origin = normalize_origin(raw, allow_loopback_http)
        except ValueError:
            bad.append(raw)
            continue
        if origin not in out:
            out.append(origin)
    return out, bad


# ----------------------------------------------------------------------------- identity
def valid_nonce(nonce):
    return isinstance(nonce, str) and bool(NONCE_RE.match(nonce))


def build_identity_body(tenant, deployment_id, primary_origin, successor_origins, nonce, issued_at):
    """The body the tenant key signs. ``allowed_origins`` = every origin the owner authorises for
    this deployment (primary first). Clients only ever follow a move this list announced."""
    if not valid_nonce(nonce):
        raise ValueError('bad nonce')
    if not DEPLOYMENT_ID_RE.match(deployment_id or ''):
        raise ValueError('bad deployment id')
    origins = [primary_origin]
    for o in successor_origins:
        if o not in origins:
            origins.append(o)
    return {
        'type': IDENTITY_TYPE, 'v': IDENTITY_VERSION, 'tenant': tenant,
        'deployment_id': deployment_id, 'allowed_origins': origins[:MAX_ALLOWED_ORIGINS],
        'api_versions': ['v1'], 'nonce': nonce, 'issued_at': issued_at,
    }


# ----------------------------------------------------------------------------- binding
def evaluate_binding(config_origin, expected_deployment_id, binding):
    """Offline decision taken at every start, before any network call.

    ``binding`` = {origin, deployment_id, allowed_origins[]} stored at activation (or None).
    -> 'ok' | 'unbound' | 'move_pending' | 'wrong_server'
       ok            the configured origin is the bound one
       unbound       installed before Phase 10: bind on the next verified online check
       move_pending  the configured origin differs but the bound server had authorised it; the
                     client must still fetch and verify a signed identity from the new origin
       wrong_server  anything else: do NOT talk to it, do NOT send credentials
    An installer-provided deployment id that disagrees with the binding is wrong_server.
    """
    if binding is None:
        return 'unbound'
    if expected_deployment_id and expected_deployment_id != binding.get('deployment_id'):
        return 'wrong_server'
    if config_origin == binding.get('origin'):
        return 'ok'
    if config_origin in (binding.get('allowed_origins') or []):
        return 'move_pending'
    return 'wrong_server'


# ----------------------------------------------------------------------------- connections
def classify_ip(prev_ip, new_ip):
    if not new_ip:
        return 'none'
    if not prev_ip:
        return 'first'
    return 'same' if prev_ip == new_ip else 'changed'


def observe_decision(open_row, ip, now_ts, *, gap_s=1800, touch_s=300):
    """Fold one observation into the history without writing on every 60 s heartbeat.

    ``open_row``: None or {'ip', 'last_seen_ts'} for the newest still-open row of this
    installation. -> 'create' | 'rotate' | 'touch' | 'skip'
      create  nothing open
      rotate  the address changed or the silence exceeded gap_s: close it, open a new row
      touch   same address, last write older than touch_s: update last_seen
      skip    same address, written recently: do nothing
    """
    if not ip:
        return 'skip'
    if not open_row:
        return 'create'
    if open_row['ip'] != ip or now_ts - open_row['last_seen_ts'] > gap_s:
        return 'rotate'
    return 'touch' if now_ts - open_row['last_seen_ts'] >= touch_s else 'skip'


def connection_status(last_seen_ts, now_ts, *, online_s=300):
    return 'online' if now_ts - last_seen_ts <= online_s else 'offline'


def sanitize_local_ips(values, limit=4):
    """Agent-reported LAN addresses: only private / link-local, at most ``limit``, de-duplicated.
    A public address in this field is rejected: it would let a client claim where it is."""
    out = []
    if not isinstance(values, (list, tuple)):
        return out
    for value in values:
        try:
            addr = ipaddress.ip_address(str(value).strip())
        except ValueError:
            continue
        if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
            continue
        if not (addr.is_link_local or office_logic._is_non_public(addr)):
            continue
        if str(addr) not in out:
            out.append(str(addr))
        if len(out) >= limit:
            break
    return out


# ----------------------------------------------------------------------------- egress
def egress_status(ip, gateway_ranges_text, policy):
    """Compare the observed public IP with a gateway's declared static egress addresses.
    policy: 'none' | 'expected'. -> 'na' | 'match' | 'mismatch' | 'unknown'."""
    if policy == 'none' or not gateway_ranges_text:
        return 'na'
    nets, _bad = office_logic.parse_cidrs(gateway_ranges_text)
    try:
        addr = ipaddress.ip_address((ip or '').strip())
    except ValueError:
        return 'unknown'
    return 'match' if any(addr.version == n.version and addr in n for n in nets) else 'mismatch'


def validate_egress_ranges(text):
    """Egress ranges must be PUBLIC and specific. -> (nets, error_or_None)."""
    nets, bad = office_logic.parse_cidrs(text)
    if bad:
        return nets, 'Not a valid address range: %s' % ', '.join(bad[:5])
    for net in nets:
        if any(net.version == p.version and net.subnet_of(p) for p in office_logic._NON_PUBLIC):
            return nets, 'Private ranges cannot be egress addresses (%s).' % net
        if (net.version == 4 and net.prefixlen < 24) or (net.version == 6 and net.prefixlen < 48):
            return nets, ("Range %s is too broad: list the gateway's own addresses "
                          "(IPv4 /24 or smaller)." % net)
    return nets, None


# ----------------------------------------------------------------------------- diagnostics
SEVERITY = {'ok': 0, 'info': 1, 'warn': 2, 'fail': 3}


def overall(checks):
    """checks: iterable of dicts with 'status' in ok/info/warn/fail -> the worst status."""
    worst = 'ok'
    for check in checks:
        status = check.get('status') if check.get('status') in SEVERITY else 'fail'   # unknown = fail
        if SEVERITY[status] > SEVERITY[worst]:
            worst = status
    return worst


def proxy_hint(observed_ips, proxy_mode_enabled):
    """If most observed 'public' addresses are private/loopback, Odoo sits behind a reverse proxy
    whose forwarded address is not trusted: every device would look as if it were at the proxy."""
    seen = [i for i in observed_ips if i]
    if len(seen) < 3:
        return 'info'
    bad = 0
    for ip in seen:
        try:
            if office_logic._is_non_public(ipaddress.ip_address(ip)):
                bad += 1
        except ValueError:
            bad += 1
    if bad * 2 >= len(seen):
        return 'warn' if proxy_mode_enabled else 'fail'
    return 'ok'


# ----------------------------------------------------------------------------- client config
def client_config(origin, api_path, tenant, deployment_id):
    """What the installers write. The expected deployment id makes even the first connection
    verifiable (no trust-on-first-use gap)."""
    return {
        'browser': {'odooBaseUrl': origin, 'apiPath': api_path, 'tenantSlug': tenant,
                    'deploymentId': deployment_id, 'pinnedSpkiSha256': [], 'logLevel': 'info'},
        'agent': {'odoo_base_url': origin, 'api_path': api_path, 'tenant_slug': tenant,
                  'deployment_id': deployment_id, 'pinned_spki_sha256': []},
    }
