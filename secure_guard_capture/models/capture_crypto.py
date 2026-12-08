# -*- coding: utf-8 -*-
"""Encryption of stored screenshots: AES-256-GCM, no Odoo imports.

Pictures are encrypted before they reach the database/filestore, so a copy of the filestore, a
database dump or a backup does not contain readable screen content. The key is derived from the
server secret ``SG_FIELD_ENCRYPTION_KEY`` (the one that already protects the tenant signing keys)
with its own domain label, so a screenshot key is never a signing-key key.

The associated data binds a blob to ONE tenant, computer and capture: a blob copied onto another
row does not decrypt.

Layout: ``b'SGS1' || nonce(12) || ciphertext || tag(16)``.
"""
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b'SGS1'


class CaptureCryptoError(Exception):
    """The blob cannot be decrypted (wrong key, other row, or tampered)."""


def derive_key(secret):
    if not isinstance(secret, str) or len(secret) < 16:
        raise CaptureCryptoError('encryption secret is not configured')
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b'secure-guard/screenshot-encryption').derive(secret.encode('utf-8'))


def aad_for(company_id, device_id, capture_id):
    return ('sg-screenshot:%d:%d:%s' % (company_id, device_id, capture_id)).encode('ascii')


def seal(key, plaintext, aad):
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def unseal(key, blob, aad):
    if not isinstance(blob, (bytes, bytearray)) or blob[:4] != MAGIC or len(blob) < 4 + 12 + 16:
        raise CaptureCryptoError('unknown format')
    try:
        return AESGCM(key).decrypt(bytes(blob[4:16]), bytes(blob[16:]), aad)
    except InvalidTag as exc:
        raise CaptureCryptoError('cannot be decrypted (wrong key, other record or tampered)') from exc
