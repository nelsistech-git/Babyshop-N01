# -*- coding: utf-8 -*-
"""Connection key = ``SPC1.<payload>.<check>.<serial>`` (must match browser/src/security/connection-key.js).

The server address, tenant and deployment id travel inside the key, so the person installing
Secure PC types only this one key, once, and never sees an IP address or URL.
No Odoo imports: unit-testable on its own.
"""
import base64
import hashlib
import json

PREFIX = 'SPC1'


def build_connection_key(origin, api_path, tenant, deployment_id, serial):
    raw = json.dumps({'o': origin, 'p': api_path, 't': tenant, 'd': deployment_id},
                     separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    payload = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    check = hashlib.sha256(payload.encode('utf-8')).hexdigest()[:4]
    return '%s.%s.%s.%s' % (PREFIX, payload, check, serial)
