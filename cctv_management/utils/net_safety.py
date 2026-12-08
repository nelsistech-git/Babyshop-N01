# -*- coding: utf-8 -*-
"""Small helpers that keep camera URLs and API keys from being abused."""
import hmac
from urllib.parse import urlparse

STREAM_SCHEMES = ('rtsp', 'rtsps', 'rtmp', 'http', 'https')
HTTP_SCHEMES = ('http', 'https')


def constant_time_eq(a, b):
    """Compare two secrets without leaking where they differ."""
    if not a or not b:
        return False
    return hmac.compare_digest(str(a).encode('utf-8'), str(b).encode('utf-8'))


def url_scheme_ok(url, schemes=STREAM_SCHEMES):
    """True only for the listed schemes. Blocks file://, concat:, data:, pipe: etc. that ffmpeg would
    otherwise happily open on the Odoo server."""
    try:
        p = urlparse((url or '').strip())
    except ValueError:
        return False
    return p.scheme.lower() in schemes and bool(p.netloc)
