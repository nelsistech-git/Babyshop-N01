# -*- coding: utf-8 -*-
"""Pure rules for screenshots and camera sessions: no Odoo imports, so they run under plain
``python3`` (``tests/test_capture_logic_standalone.py``).

What decides what
-----------------
* How often a computer may be captured, how large and how sharp the picture may be, which programs
  suppress a capture: ``screenshot_options`` / ``clamp_interval``.  The result is part of the
  SIGNED policy; the agent enforces it and the server enforces it again (``throttle_check``).
* Whether an uploaded picture is acceptable: ``validate_screenshot_upload`` (size, JPEG structure,
  declared dimensions, SHA-256, time window).  The server never stores what fails.
* The life of a camera session: ``camera_next`` is the ONLY place that says which state change
  is possible.  The agents implement the same table; ``tools/gen_capture_vectors.py`` generates the
  shared vectors that prove it.

Nothing here can switch the camera on by itself: a session needs an authorised administrator's
request AND the employee's explicit consent on the computer (see doc/SECURITY.md).
"""
import base64
import binascii
import hashlib
import re
from datetime import datetime, timedelta

# --------------------------------------------------------------------------- screenshot limits
SHOT_MIN_INTERVAL = 60                  # seconds; a company minimum can only raise this
SHOT_MAX_INTERVAL = 86400
SHOT_DEFAULT_INTERVAL = 600
SHOT_DIMENSION_RANGE = (640, 2560)      # longest side in pixels
SHOT_DEFAULT_DIMENSION = 1280
SHOT_QUALITY_RANGE = (30, 85)
SHOT_DEFAULT_QUALITY = 60
MAX_IMAGE_BYTES = 360_000               # decoded JPEG; base64 of it fits in the agent's 512 KB local-channel line
MIN_IMAGE_SIDE = 64
MAX_IMAGE_SIDE = 4096
MAX_SKIP_PROCESSES = 50
SHOT_FUTURE_SKEW = timedelta(seconds=300)
SHOT_MAX_AGE = timedelta(days=2)        # a queued capture older than this is not uploaded
SHOT_EARLY_FACTOR = 0.5                 # the server accepts a capture once half the interval has passed
SHOT_BODY_LIMIT = 700 * 1024            # request body limit for the upload route (base64 + JSON)

# --------------------------------------------------------------------------- camera limits
CAMERA_MIN_SECONDS = 30
CAMERA_MAX_SECONDS = 3600
CAMERA_DEFAULT_SECONDS = 300
CAMERA_REQUEST_TTL = timedelta(minutes=10)      # an unanswered request expires
CAMERA_END_GRACE = timedelta(seconds=60)        # after started_at + max_seconds the server closes it
CAMERA_REASON_MIN = 10
CAMERA_REASON_MAX = 500

_CTRL = re.compile(r'[\x00-\x1f\x7f]')
_PROCESS = re.compile(r'^[a-z0-9][a-z0-9._ +()-]{0,126}$')
_CAPTURE_ID = re.compile(r'^[A-Za-z0-9_-]{16,64}$')
_HEX64 = re.compile(r'^[0-9a-f]{64}$')
ISO_Z = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')


class CaptureError(ValueError):
    """A rejected upload or request. ``code`` is a stable machine-readable reason."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


# =========================================================================== screenshot policy
def clamp_interval(device_seconds, company_default, company_minimum):
    """The capture interval a computer is given.

    ``device_seconds`` 0/None = "use the company default".  The result is never below the company
    minimum, never below the absolute minimum and never above a day."""
    base = device_seconds if device_seconds else company_default
    floor = max(SHOT_MIN_INTERVAL, int(company_minimum or 0))
    return max(floor, min(SHOT_MAX_INTERVAL, int(base or SHOT_DEFAULT_INTERVAL)))


def clamp(value, lo, hi, default):
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def normalize_process_name(name):
    """Executable file name only, lower case ('keepass.exe'): never a path."""
    if not isinstance(name, str):
        return None
    name = name.strip().lower()
    if not name or _CTRL.search(name) or any(ch in name for ch in '/\\:*?"<>|'):
        return None
    return name if _PROCESS.match(name) else None


def parse_process_text(text):
    """Owner-entered text (one program per line or comma separated) -> (valid list, invalid list)."""
    good, bad = [], []
    for token in re.split(r'[\n,;]+', text or ''):
        token = token.strip()
        if not token:
            continue
        n = normalize_process_name(token)
        if n:
            if n not in good:
                good.append(n)
        else:
            bad.append(token)
    return sorted(good)[:MAX_SKIP_PROCESSES], bad


def screenshot_options(interval, dimension, quality, skip_processes):
    """The ``categories.screenshot`` options of the signed policy (besides ``enabled``)."""
    return {
        'interval_seconds': clamp(interval, SHOT_MIN_INTERVAL, SHOT_MAX_INTERVAL, SHOT_DEFAULT_INTERVAL),
        'max_dimension': clamp(dimension, *SHOT_DIMENSION_RANGE, SHOT_DEFAULT_DIMENSION),
        'jpeg_quality': clamp(quality, *SHOT_QUALITY_RANGE, SHOT_DEFAULT_QUALITY),
        'skip_processes': sorted(set(skip_processes or ()))[:MAX_SKIP_PROCESSES],
    }


def camera_options(max_session_seconds):
    return {'max_session_seconds': clamp(max_session_seconds, CAMERA_MIN_SECONDS,
                                         CAMERA_MAX_SECONDS, CAMERA_DEFAULT_SECONDS)}


# =========================================================================== screenshot upload
def jpeg_info(raw):
    """-> (width, height) of a structurally valid baseline/progressive JPEG, else CaptureError.

    Walks the marker segments up to the start of scan; requires SOI first, a frame header, and EOI
    last. It does not decode pixels. Its job is to refuse things that are not a picture and to make
    the declared size trustworthy."""
    if len(raw) < 128 or raw[:3] != b'\xff\xd8\xff' or raw[-2:] != b'\xff\xd9':
        raise CaptureError('not_jpeg')
    i, n, size = 2, len(raw), None
    while i < n - 1:
        if raw[i] != 0xFF:
            raise CaptureError('bad_jpeg')
        while i < n and raw[i] == 0xFF:        # fill bytes
            i += 1
        marker = raw[i]
        i += 1
        if marker in (0x01,) or 0xD0 <= marker <= 0xD8:
            continue                            # standalone markers
        if marker == 0xD9:
            break
        if i + 2 > n:
            raise CaptureError('bad_jpeg')
        seglen = (raw[i] << 8) | raw[i + 1]
        if seglen < 2 or i + seglen > n:
            raise CaptureError('bad_jpeg')
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if seglen < 8:
                raise CaptureError('bad_jpeg')
            size = ((raw[i + 5] << 8) | raw[i + 6], (raw[i + 3] << 8) | raw[i + 4])   # (w, h)
        if marker == 0xDA:                      # start of scan: entropy-coded data follows
            break
        i += seglen
    if not size:
        raise CaptureError('bad_jpeg')
    return size


def validate_screenshot_upload(body, now, max_bytes=MAX_IMAGE_BYTES):
    """Shape and content check of ``POST /devices/me/screenshots`` ->
    ``{'capture_id', 'captured_at' (datetime), 'width', 'height', 'raw' (bytes), 'sha256'}``.

    Codes: malformed, bad_capture_id, bad_trigger, bad_time, future, too_old, bad_size,
    bad_encoding, too_large, not_jpeg, bad_jpeg, size_mismatch, hash_mismatch."""
    if not isinstance(body, dict):
        raise CaptureError('malformed')
    allowed = {'capture_id', 'captured_at', 'trigger', 'width', 'height', 'sha256', 'image_b64',
               'format'}
    if set(body) - allowed:
        raise CaptureError('malformed')
    cid = body.get('capture_id')
    if not isinstance(cid, str) or not _CAPTURE_ID.match(cid):
        raise CaptureError('bad_capture_id')
    if body.get('trigger') != 'scheduled':
        raise CaptureError('bad_trigger')
    if body.get('format', 'jpeg') != 'jpeg':
        raise CaptureError('malformed')
    ts = body.get('captured_at')
    if not isinstance(ts, str) or not ISO_Z.match(ts):
        raise CaptureError('bad_time')
    try:
        at = datetime.strptime(ts, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        raise CaptureError('bad_time') from None
    if at > now + SHOT_FUTURE_SKEW:
        raise CaptureError('future')
    if at < now - SHOT_MAX_AGE:
        raise CaptureError('too_old')
    for key in ('width', 'height'):
        v = body.get(key)
        if isinstance(v, bool) or not isinstance(v, int) or not MIN_IMAGE_SIDE <= v <= MAX_IMAGE_SIDE:
            raise CaptureError('bad_size')
    b64 = body.get('image_b64')
    if not isinstance(b64, str) or len(b64) > (max_bytes * 4) // 3 + 8:
        raise CaptureError('too_large' if isinstance(b64, str) else 'bad_encoding')
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise CaptureError('bad_encoding') from None
    if len(raw) > max_bytes:
        raise CaptureError('too_large')
    w, h = jpeg_info(raw)
    if (w, h) != (body['width'], body['height']):
        raise CaptureError('size_mismatch')
    digest = hashlib.sha256(raw).hexdigest()
    declared = body.get('sha256')
    if not isinstance(declared, str) or not _HEX64.match(declared) or declared != digest:
        raise CaptureError('hash_mismatch')
    return {'capture_id': cid, 'captured_at': at, 'width': w, 'height': h, 'raw': raw,
            'sha256': digest}


def throttle_check(last_accepted, now, interval_seconds, accepted_today, daily_cap):
    """-> None when the capture may be stored, else 'too_frequent' or 'daily_cap'.

    The agent already spaces captures by the signed interval; the server accepts a picture when at
    least half the interval has passed since the previous one (clock drift, a catch-up after sleep)
    and refuses more than ``daily_cap`` per computer per day."""
    if accepted_today >= daily_cap:
        return 'daily_cap'
    if last_accepted is not None and (now - last_accepted).total_seconds() < \
            interval_seconds * SHOT_EARLY_FACTOR:
        return 'too_frequent'
    return None


def expires_at(received, retention_days):
    return received + timedelta(days=int(retention_days))


# =========================================================================== camera sessions
# state -> {event: next state}.  'requested': an administrator asked; 'offered': the computer
# fetched the request and shows it to the employee; 'active': the employee said yes and the visible
# indicator is on; the others are final.
CAMERA_STATES = ('requested', 'offered', 'active', 'ended', 'declined', 'expired', 'cancelled')
CAMERA_FINAL = frozenset({'ended', 'declined', 'expired', 'cancelled'})
CAMERA_TRANSITIONS = {
    'requested': {'offer': 'offered', 'cancel': 'cancelled', 'expire': 'expired'},
    'offered': {'offer': 'offered', 'allow': 'active', 'decline': 'declined',
                'cancel': 'cancelled', 'expire': 'expired'},
    'active': {'end': 'ended'},
}
CAMERA_END_REASONS = ('employee', 'admin', 'timeout', 'policy', 'revoked', 'agent_stopped')
CAMERA_AGENT_END_REASONS = ('employee', 'timeout', 'policy', 'agent_stopped')


class CameraTransitionError(ValueError):
    pass


def camera_next(state, event):
    """-> the new state, or raise CameraTransitionError. Final states accept nothing."""
    try:
        return CAMERA_TRANSITIONS[state][event]
    except KeyError:
        raise CameraTransitionError('%s is not possible while the session is %s' % (event, state)) \
            from None


def validate_camera_request(reason, seconds, company_cap):
    """-> (clean reason, seconds). The reason is shown to the employee, so it must be a real
    sentence and printable."""
    if not isinstance(reason, str):
        raise CaptureError('bad_reason')
    reason = reason.strip()
    if _CTRL.search(reason.replace('\n', ' ')) or not CAMERA_REASON_MIN <= len(reason) <= CAMERA_REASON_MAX:
        raise CaptureError('bad_reason')
    cap = clamp(company_cap, CAMERA_MIN_SECONDS, CAMERA_MAX_SECONDS, CAMERA_DEFAULT_SECONDS)
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not CAMERA_MIN_SECONDS <= seconds <= cap:
        raise CaptureError('bad_duration')
    return reason, seconds


def camera_request_expired(requested_at, now):
    return now - requested_at > CAMERA_REQUEST_TTL


def camera_overdue(started_at, max_seconds, now):
    """True when an active session is past its limit plus the grace period (the server then closes
    it as a timeout even if the computer never reported the end, e.g. it lost power)."""
    return now > started_at + timedelta(seconds=max_seconds) + CAMERA_END_GRACE


def camera_gate(state, device_ok, camera_enabled_company, camera_enabled_device, notice_ack_ok):
    """Why a camera session cannot be requested right now, or None. Order = what the owner should
    fix first."""
    if state != 'approved' or not device_ok:
        return 'device_not_approved'
    if not camera_enabled_company:
        return 'company_disabled'
    if not camera_enabled_device:
        return 'device_not_permitted'
    if not notice_ack_ok:
        return 'notice_not_acknowledged'
    return None


# =========================================================================== what an agent derives
def effective_capture(categories, notice_version, ack_required, acked_version):
    """Reference for what an agent does with a policy it has ALREADY verified (signature, tenant,
    device, validity window): which capture features may run now and with which limits.

    The agent clamps again on its own - a signed policy with ``interval_seconds: 5`` still yields
    60 - and both features are closed until the employee notice has been published and, if the
    company requires it, acknowledged on this computer. Used by tools/gen_capture_vectors.py; the
    Windows and macOS agents implement the same function and are tested against the vectors."""
    gate = bool(notice_version and notice_version > 0
                and (not ack_required or (acked_version or 0) >= notice_version))
    cats = categories if isinstance(categories, dict) else {}
    out = {'screenshot': None, 'camera': None}
    shot = cats.get('screenshot')
    if gate and isinstance(shot, dict) and shot.get('enabled') is True:
        skip = []
        for item in (shot.get('skip_processes') or [])[:MAX_SKIP_PROCESSES]:
            n = normalize_process_name(item)
            if n and n not in skip:
                skip.append(n)
        out['screenshot'] = {
            'interval_seconds': clamp(shot.get('interval_seconds'), SHOT_MIN_INTERVAL,
                                      SHOT_MAX_INTERVAL, SHOT_DEFAULT_INTERVAL),
            'max_dimension': clamp(shot.get('max_dimension'), *SHOT_DIMENSION_RANGE,
                                   SHOT_DEFAULT_DIMENSION),
            'jpeg_quality': clamp(shot.get('jpeg_quality'), *SHOT_QUALITY_RANGE,
                                  SHOT_DEFAULT_QUALITY),
            'skip_processes': sorted(skip),
        }
    cam = cats.get('camera')
    if gate and isinstance(cam, dict) and cam.get('enabled') is True:
        out['camera'] = {'max_session_seconds': clamp(
            cam.get('max_session_seconds'), CAMERA_MIN_SECONDS, CAMERA_MAX_SECONDS,
            CAMERA_DEFAULT_SECONDS)}
    return out
