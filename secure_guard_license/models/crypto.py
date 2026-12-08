# -*- coding: utf-8 -*-
"""Security primitives for the licence module.

Deliberately free of Odoo imports so every function can be unit-tested in isolation
and cross-checked against the browser's Node implementation (see tests/).

Contents
--------
* serial generation / normalisation / HMAC hashing
* AES-256-GCM sealing of the tenant signing key
* Ed25519 key generation, signing, verification
* canonical JSON (must match browser/src/security/canonical-json.js)
* short-lived device tokens
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- serials
# Crockford base32: no I, L, O, U -> no look-alike characters when typed by hand.
SERIAL_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
SERIAL_LENGTH = 32          # 32 symbols * 5 bits = 160 bits of entropy
SERIAL_GROUP = 4
_SERIAL_DOMAIN = b'sg-license-serial-v1:'


def generate_serial():
    """Return a new serial such as ``K3F9-...`` (8 groups of 4), 160 bits of CSPRNG output.

    ``byte & 31`` is unbiased because 256 is a multiple of 32.
    """
    raw = ''.join(SERIAL_ALPHABET[b & 31] for b in secrets.token_bytes(SERIAL_LENGTH))
    return '-'.join(raw[i:i + SERIAL_GROUP] for i in range(0, SERIAL_LENGTH, SERIAL_GROUP))


def normalize_serial(text):
    """Canonicalise user input (case, spaces, hyphens, O/I/L look-alikes). None if invalid."""
    if not isinstance(text, str) or not text or len(text) > 64:
        return None
    s = text.strip().upper().replace('-', '').replace(' ', '')
    s = s.translate(str.maketrans('OIL', '011'))
    if len(s) != SERIAL_LENGTH or any(c not in SERIAL_ALPHABET for c in s):
        return None
    return '-'.join(s[i:i + SERIAL_GROUP] for i in range(0, SERIAL_LENGTH, SERIAL_GROUP))


def hash_serial(hmac_key, serial):
    """HMAC-SHA256(server key, canonical serial). Only this value is ever stored."""
    return hmac.new(hmac_key, _SERIAL_DOMAIN + serial.encode('ascii'), hashlib.sha256).hexdigest()


def hash_fingerprint(hmac_key, fingerprint):
    """Server-side keyed hash of the client's (already salted) device fingerprint."""
    return hmac.new(hmac_key, b'sg-device-fingerprint-v1:' + fingerprint.encode('ascii'),
                    hashlib.sha256).hexdigest()


def mask_serial(serial):
    """Display form that is safe to show: first and last group only."""
    groups = serial.split('-')
    return '-'.join([groups[0]] + ['****'] * (len(groups) - 2) + [groups[-1]])


# --------------------------------------------------------------------------- secrets
class KeyConfigError(Exception):
    """A required server secret is missing or too weak. Fails closed."""


_MIN_SECRET_LEN = 16


def load_secret(env_name, environ=None):
    value = (environ if environ is not None else os.environ).get(env_name, '')
    if len(value) < _MIN_SECRET_LEN:
        raise KeyConfigError(
            '%s is not set or shorter than %d characters' % (env_name, _MIN_SECRET_LEN))
    if value.startswith('change-me'):
        _logger.warning('%s still holds a placeholder value. Never run production like this.',
                        env_name)
    return value


def derive_key(secret, label):
    """32-byte subkey from a master secret with domain separation."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b'secure-guard/' + label.encode('ascii')).derive(secret.encode('utf-8'))


def seal(key, plaintext, aad):
    """AES-256-GCM. Output: ``v1.<b64(nonce||ciphertext||tag)>``."""
    nonce = os.urandom(12)
    return 'v1.' + base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plaintext, aad)).decode()


def unseal(key, blob, aad):
    try:
        version, _, body = blob.partition('.')
        if version != 'v1':
            raise ValueError('unknown format')
        raw = base64.b64decode(body, validate=True)
        return AESGCM(key).decrypt(raw[:12], raw[12:], aad)
    except (InvalidTag, ValueError) as exc:
        raise KeyConfigError('stored secret cannot be decrypted (wrong key or tampered)') from exc


# --------------------------------------------------------------------------- ed25519
def generate_keypair():
    """-> (private PKCS8 DER bytes, public SPKI DER base64 str)."""
    priv = Ed25519PrivateKey.generate()
    der = priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    pub = priv.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    return der, base64.b64encode(pub).decode()


def key_id_for(public_b64):
    return hashlib.sha256(base64.b64decode(public_b64)).hexdigest()[:16]


def sign_bytes(private_der, data):
    return serialization.load_der_private_key(private_der, None).sign(data)


def parse_public_key(public_b64):
    """Return an Ed25519PublicKey or None. Strict base64, SPKI DER, Ed25519 only."""
    try:
        if not isinstance(public_b64, str) or len(public_b64) > 200:
            return None
        key = serialization.load_der_public_key(base64.b64decode(public_b64, validate=True))
        return key if isinstance(key, Ed25519PublicKey) else None
    except Exception:  # noqa: BLE001 - any parse failure means invalid
        return None


def verify_bytes(public_b64, data, signature_b64):
    key = parse_public_key(public_b64)
    if key is None:
        return False
    try:
        key.verify(base64.b64decode(signature_b64, validate=True), data)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


# --------------------------------------------------------------------------- canonical JSON
def canonical_json(value):
    """Sorted keys, no whitespace, UTF-8, non-ASCII kept as-is, NaN/Infinity rejected.

    Must produce byte-identical output to browser/src/security/canonical-json.js.
    Lease bodies only contain strings and integers, which both sides render identically.
    """
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False)


def sign_lease(private_der, key_id, body):
    sig = sign_bytes(private_der, canonical_json(body).encode('utf-8'))
    return {'key_id': key_id, 'signature': base64.b64encode(sig).decode(), 'body': body}


# --------------------------------------------------------------------------- device tokens
_TOKEN_DOMAIN = b'sg-device-token-v1\x00'   # domain separation: a token can never be a lease
TOKEN_PREFIX = 'sgt1'


def _b64u(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


def _b64u_dec(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def make_token(private_der, payload):
    body = _b64u(canonical_json(payload).encode('utf-8'))
    sig = _b64u(sign_bytes(private_der, _TOKEN_DOMAIN + body.encode('ascii')))
    return '%s.%s.%s' % (TOKEN_PREFIX, body, sig)


def parse_token(token, public_b64, now_ts):
    """-> payload dict, or None when malformed / forged / expired / wrong type."""
    try:
        if not isinstance(token, str) or len(token) > 1024:
            return None
        prefix, body, sig = token.split('.')
        if prefix != TOKEN_PREFIX:
            return None
        key = parse_public_key(public_b64)
        if key is None:
            return None
        key.verify(_b64u_dec(sig), _TOKEN_DOMAIN + body.encode('ascii'))
        payload = json.loads(_b64u_dec(body))
        if payload.get('typ') != 'device' or int(payload['exp']) <= now_ts:
            return None
        return payload
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- misc
def sha256_hex(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def new_nonce():
    return secrets.token_urlsafe(32)


FINGERPRINT_RE = re.compile(r'^[0-9a-f]{64}$')
INSTALL_ID_RE = re.compile(r'^[0-9a-f]{32}$')
