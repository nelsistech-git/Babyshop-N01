# Install - secure_guard_device (+ secure_guard_network)

1. Copy `secure_guard_network` and `secure_guard_device` next to the other `secure_guard_*` addons (same addons path).
2. Update the apps list and install **Secure Guard - Devices** (it pulls in Network & Offices). Requires `hr`, `mail`, Python `cryptography` (already needed by the licence module).
3. Environment: the licence module's key variables must already be set (see `secure_guard_license/doc/INSTALL.md`). Behind a reverse
   proxy keep `proxy_mode = True` so the IP the server records is the computer's real public address.
4. Groups (Settings > Users): **Device Viewer**, **Device Manager** (assign employee/office, suspend), **Device Owner** (approve, reject, resume, revoke, reinstate, publish agent releases). Admin is an Owner by default.
5. Company > Secure Guard tab: heartbeat, offline threshold, policy validity, health interval/retention, "require employee and office before approval" (on by default).
6. Create Offices (Secure Guard > Configuration > Offices) with their public address ranges; the computer form then *suggests* an office. Nothing is assigned automatically.
7. Releases: Secure Guard > Configuration > Agent Releases. Upload the **signed** `.msi` / `.pkg`, Publish. The server hashes the file itself.
8. Tests (needs a test database): `odoo -d test --test-tags /secure_guard_device,/secure_guard_license --stop-after-init -i secure_guard_device`.
   Without Odoo: `python3 odoo-addons/secure_guard_device/tests/test_device_logic_standalone.py`.

No data migration: new tables only. Existing licence data is untouched; `secure_guard_license/controllers/main.py` gained one additive branch (a handler may return a raw response, used for the package download).
