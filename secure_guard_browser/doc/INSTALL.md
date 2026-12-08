# Install / upgrade

```bash
pip install -r odoo-addons/requirements.txt          # argon2-cffi, cryptography, ...
export SG_LICENSE_HMAC_KEY=...  SG_FIELD_ENCRYPTION_KEY=...  # already required by Phase 03
odoo -d <db> -u secure_guard_license,secure_guard_browser --stop-after-init
odoo -d <db> -i secure_guard_browser --test-tags /secure_guard_browser --stop-after-init   # run tests
```
1. Give your administrators the **Browser Users Manager** group (Settings > Users).
2. *Browser Users > Password Policies*: review the defaults (a policy is created automatically).
3. *Browser Users > Browser Configuration*: set the https ERP address for each company.
4. Create a Browser User, **Activate**, hand over the one-time password, then *User Access*: grant
   the device (devices appear after the browser is activated with a licence).

Reverse proxy: keep `proxy_mode = True` so client IPs reach login history and alerts.
Pure-Python tests without Odoo: `python3 odoo-addons/secure_guard_browser/tests/test_primitives.py`.
Static wiring check: `python3 tools/validate_phase04.py`.
