# -*- coding: utf-8 -*-
"""One import point for the licence module's Odoo-free crypto helpers (canonical JSON, Ed25519,
hashes), so the device module signs and hashes exactly as the licence module does."""
from odoo.addons.secure_guard_license.models.crypto import (  # noqa: F401
    canonical_json,
    sha256_hex,
    sign_lease,
)
