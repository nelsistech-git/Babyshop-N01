# -*- coding: utf-8 -*-
"""Security primitives for browser-user authentication.

Deliberately free of Odoo imports so every function is unit-testable in isolation
(``tests/test_primitives.py`` loads this file directly, without an Odoo install).

Contents
--------
* Browser User ID normalisation
* password hashing (argon2id when ``argon2-cffi`` is installed, scrypt otherwise)
* temporary password generation and password-policy validation
* opaque token generation and keyed hashing (session, refresh and ticket tokens)
* RFC 6238 TOTP (HMAC-SHA1, 6 digits, 30 s) with replay protection
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import unicodedata
from urllib.parse import quote

try:  # preferred backend, listed in odoo-addons/requirements.txt
    from argon2 import PasswordHasher
    from argon2 import exceptions as _argon2_exc
    _ARGON2 = PasswordHasher()       # argon2id, RFC 9106 "low memory" profile
except ImportError:                  # pragma: no cover - depends on the environment
    _ARGON2 = None
    _argon2_exc = None


class PasswordBackendError(Exception):
    """A stored hash needs a backend that is not installed. Fails closed (never 'ok')."""


# --------------------------------------------------------------------------- user id
LOGIN_RE = re.compile(r'^[a-z0-9][a-z0-9._@-]{1,62}[a-z0-9]$')


def normalize_login(text):
    """Canonical Browser User ID (case-insensitive) or None when malformed."""
    if not isinstance(text, str) or not text or len(text) > 128:
        return None
    value = unicodedata.normalize('NFKC', text).strip().lower()
    return value if LOGIN_RE.match(value) else None


# --------------------------------------------------------------------------- passwords
MAX_PASSWORD_LEN = 128           # what a user may set
MAX_VERIFY_LEN = 256             # longer inputs are rejected without hashing (DoS guard)
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1


def _prep(password):
    return unicodedata.normalize('NFKC', password).encode('utf-8')


def _b64(raw):
    return base64.b64encode(raw).decode('ascii').rstrip('=')


def _b64d(text):
    return base64.b64decode(text + '=' * (-len(text) % 4))


def backend_name():
    return 'argon2id' if _ARGON2 else 'scrypt'


def hash_password(password, force_scrypt=False):
    """-> self-describing hash string. Plaintext is never stored or logged anywhere."""
    if not isinstance(password, str) or not password:
        raise ValueError('password must be a non-empty string')
    data = _prep(password)
    if _ARGON2 and not force_scrypt:
        return _ARGON2.hash(data)
    salt = os.urandom(16)
    digest = hashlib.scrypt(data, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                            maxmem=128 * 1024 * 1024, dklen=32)
    return '$scrypt$n=%d,r=%d,p=%d$%s$%s' % (SCRYPT_N, SCRYPT_R, SCRYPT_P, _b64(salt),
                                             _b64(digest))


def verify_password(stored, password):
    """True only when ``password`` matches. Any malformed input is simply False."""
    if not isinstance(stored, str) or not isinstance(password, str) or not password \
            or len(password) > MAX_VERIFY_LEN:
        return False
    data = _prep(password)
    if stored.startswith('$argon2'):
        if not _ARGON2:
            raise PasswordBackendError('argon2-cffi is required to verify this password hash')
        try:
            return bool(_ARGON2.verify(stored, data))
        except (_argon2_exc.VerifyMismatchError, _argon2_exc.VerificationError,
                _argon2_exc.InvalidHashError):
            return False
    if stored.startswith('$scrypt$'):
        try:
            _empty, _alg, params, salt, digest = stored.split('$')
            kv = dict(item.split('=') for item in params.split(','))
            n, r, p = int(kv['n']), int(kv['r']), int(kv['p'])
            if not (2 ** 10 <= n <= 2 ** 17 and 1 <= r <= 16 and 1 <= p <= 4):
                return False
            expected = _b64d(digest)
            got = hashlib.scrypt(data, salt=_b64d(salt), n=n, r=r, p=p,
                                 maxmem=256 * 1024 * 1024, dklen=len(expected))
            return hmac.compare_digest(got, expected)
        except (ValueError, KeyError, TypeError):
            return False
    return False


def needs_rehash(stored):
    """True when a verified hash should be replaced (weaker backend or old parameters)."""
    if stored.startswith('$argon2'):
        return bool(_ARGON2 and _ARGON2.check_needs_rehash(stored))
    return bool(_ARGON2)       # scrypt (or unknown) -> upgrade as soon as argon2 is available


_DUMMY = {}


def dummy_verify(password='x'):
    """Burn the same CPU as a real verification (unknown user, unusable account).

    Keeps the response time of "no such user" close to "wrong password".
    """
    if 'hash' not in _DUMMY:
        _DUMMY['hash'] = hash_password(secrets.token_urlsafe(18))
    verify_password(_DUMMY['hash'], password if isinstance(password, str) and password else 'x')
    return False


# --------------------------------------------------------------------------- policy
COMMON_PASSWORDS = frozenset([
    'password', 'password1', 'password123', 'passw0rd', 'qwerty123', 'qwertyuiop', '12345678',
    '123456789', '1234567890', 'iloveyou', 'admin123', 'welcome1', 'welcome123', 'letmein123',
    'changeme', 'changeme123', 'abc12345', 'monkey123', 'dragon123', 'football1', 'secret123',
])
_UPPER, _LOWER = 'ABCDEFGHJKMNPQRSTUVWXYZ', 'abcdefghijkmnpqrstuvwxyz'      # no I, L, O
_DIGITS, _SYMBOLS = '23456789', '!#$%*+-=?@'                                # no 0, 1


def validate_password(password, min_length=12, require_upper=True, require_lower=True,
                      require_digit=True, require_symbol=False, forbid=()):
    """-> list of human-readable problems (empty list = acceptable).

    ``forbid`` holds strings the password must not contain (login, employee name parts):
    only entries of 4+ characters are checked, to avoid rejecting on short common words.
    """
    problems = []
    if not isinstance(password, str):
        return ['The password is required.']
    if len(password) < min_length:
        problems.append('Use at least %d characters.' % min_length)
    if len(password) > MAX_PASSWORD_LEN:
        problems.append('Use at most %d characters.' % MAX_PASSWORD_LEN)
    if require_upper and not any(c.isupper() for c in password):
        problems.append('Add an upper-case letter.')
    if require_lower and not any(c.islower() for c in password):
        problems.append('Add a lower-case letter.')
    if require_digit and not any(c.isdigit() for c in password):
        problems.append('Add a digit.')
    if require_symbol and not any(not c.isalnum() and not c.isspace() for c in password):
        problems.append('Add a symbol such as ! # $ %% * + - = ? @.')
    if any(c.isspace() for c in (password[:1], password[-1:])):
        problems.append('The password must not start or end with a space.')
    lowered = password.lower()
    if lowered in COMMON_PASSWORDS or len(set(lowered)) <= 2:
        problems.append('That password is too easy to guess.')
    for item in forbid:
        if isinstance(item, str) and len(item) >= 4 and item.lower() in lowered:
            problems.append('The password must not contain your name or User ID.')
            break
    return problems


def generate_temp_password(length=16, require_symbol=True):
    """CSPRNG password with at least one of each class and no look-alike characters."""
    length = max(12, min(int(length), 64))
    chars = [secrets.choice(_UPPER), secrets.choice(_LOWER), secrets.choice(_DIGITS)]
    if require_symbol:
        chars.append(secrets.choice(_SYMBOLS))
    pool = _UPPER + _LOWER + _DIGITS + (_SYMBOLS if require_symbol else '')
    chars += [secrets.choice(pool) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


# --------------------------------------------------------------------------- tokens
ACCESS_PREFIX, REFRESH_PREFIX, TICKET_PREFIX = 'sgu1a_', 'sgu1r_', 'sgu1t_'
_TOKEN_BODY = r'[A-Za-z0-9_-]{43}'
_TOKEN_RES = {p: re.compile('^' + re.escape(p) + _TOKEN_BODY + '$')
              for p in (ACCESS_PREFIX, REFRESH_PREFIX, TICKET_PREFIX)}


def new_token(prefix):
    """256 bits of CSPRNG output, URL-safe, with a type prefix."""
    return prefix + secrets.token_urlsafe(32)


def token_well_formed(token, prefix):
    return isinstance(token, str) and bool(_TOKEN_RES[prefix].match(token))


def hash_token(key, token):
    """Keyed hash (HMAC-SHA256). Only this value is stored, so a database leak yields no
    usable token."""
    return hmac.new(key, b'sg-browser-token-v1:' + token.encode('ascii'),
                    hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- TOTP
TOTP_PERIOD, TOTP_DIGITS = 30, 6


def new_totp_secret():
    """160-bit secret as unpadded base32 (what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii').rstrip('=')


def _totp_key(secret_b32):
    return base64.b32decode(secret_b32.upper() + '=' * (-len(secret_b32) % 8))


def totp_code(secret_b32, step):
    mac = hmac.new(_totp_key(secret_b32), struct.pack('>Q', step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = (struct.unpack('>I', mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS
    return str(value).zfill(TOTP_DIGITS)


def verify_totp(secret_b32, code, now, last_step=0, window=1):
    """-> the accepted time step, or None.

    ``window`` tolerates clock drift of +-window periods. A step <= ``last_step`` is rejected,
    so a code can never be used twice (replay protection).
    """
    # ASCII digits only: ``\d`` would also match other scripts' digits.
    if not isinstance(code, str) or not re.fullmatch('[0-9]{%d}' % TOTP_DIGITS, code):
        return None
    current = int(now // TOTP_PERIOD)
    accepted = None
    for delta in range(-window, window + 1):          # no early exit: constant work
        step = current + delta
        if step > last_step and hmac.compare_digest(totp_code(secret_b32, step), code):
            accepted = step if accepted is None else accepted
    return accepted


def provisioning_uri(secret_b32, account, issuer='Secure Browser'):
    return 'otpauth://totp/%s:%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d' % (
        quote(issuer), quote(account), secret_b32, quote(issuer), TOTP_DIGITS, TOTP_PERIOD)
