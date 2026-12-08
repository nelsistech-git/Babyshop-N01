# Installation

Requires Odoo Community 17.0, PostgreSQL 13+, Python 3.10+ and `cryptography` (see
`../../requirements.txt`). Modules `hr` and `mail` ship with Odoo Community.

## 1. Secrets (mandatory, the module fails closed without them)
Two independent secrets of **at least 16 characters, ideally 32+ random bytes**, supplied through the
environment of the Odoo process (systemd `Environment=`, Docker `environment:` or a secret manager).
Never put them in the database or in `odoo.conf`.

```bash
SG_LICENSE_HMAC_KEY=$(openssl rand -base64 32)      # keys the serial / fingerprint hashes
SG_FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32)  # encrypts each tenant's licence-signing key
```
* Losing `SG_LICENSE_HMAC_KEY` makes every issued serial unrecognisable; losing
  `SG_FIELD_ENCRYPTION_KEY` makes the signing keys unreadable. **Back both up with the database.**
* Changing either value later breaks existing licences / installed clients. Treat them as permanent.
* Values starting with `change-me` (the dev examples) are accepted but logged as a warning.

## 2. Odoo configuration
```ini
addons_path = /opt/odoo/addons,/opt/secure-guard/odoo-addons
db_name     = <database>        ; REQUIRED: the API routes are auth=public and cannot choose a DB
proxy_mode  = True              ; behind nginx, so client IPs and https are read from the proxy
list_db     = False
```
Install the nginx example from `deploy/prod/nginx/secure-guard.conf.example` (TLS, `limit_req`,
`X-Forwarded-*` overwritten, not appended).

## 3. Install the module
```bash
pip install -r odoo-addons/requirements.txt
odoo -d <database> -i secure_guard_license --stop-after-init
```
or install **Secure Guard - Licensing** from Apps. Upgrade later with `-u secure_guard_license`.
The addon depends on the Phase 01 skeleton modules `secure_guard_security` and `secure_guard_audit`
(which pull in `secure_guard_core`); they are in the same `odoo-addons` folder.
No data migration is needed for 17.0.1.0.0: the Phase 01 skeleton created no tables.

## 4. Configure the tenant (once per company)
1. Settings -> Users & Companies -> Companies -> your company -> **Secure Guard** tab.
2. Enter a **Tenant ID** (e.g. `acme-corp`; lower-case letters, digits, hyphens). This is what the
   browser / agent is configured with as the tenant. It cannot change after licences exist.
3. Optionally press **Generate signing key** (otherwise created at the first activation). The public
   key id appears on the tab. The key is never rotated automatically because installed clients pin it.
4. Give users the **Licence Manager** (or **Licence Viewer**) role under Settings -> Users.
   Assigning devices to employees additionally needs *Employees: Officer*.
   Administrators receive Licence Manager automatically.

## 5. Issue a licence
Secure Guard -> Licences -> **Generate License** -> choose company, plan (limits can be adjusted),
quantity. Copy the serial(s) from the dialog: they are **not recoverable** afterwards (use
*Re-issue Serial* on the licence if one is lost). By default the term starts at the first successful
installation; tick *Start the term now* to start immediately.

## 6. Point the software at it
Browser/agent configuration: server URL `https://erp.<company>`, tenant = the Tenant ID, API path
`/sg/api/v1`. The user types the serial into the launcher's activation screen.

## 7. Remote revocation from automation (optional)
Create an Odoo API key for a Licence Manager (Preferences -> Account Security -> New API Key) and
call `POST /sg/api/v1/license/revoke` (see `API.md`).

## Verifying the installation
```bash
odoo -d <test-db> -u secure_guard_license --test-tags /secure_guard_license --stop-after-init
```
84 tests should pass. An end-to-end run of the real Phase 02 browser client against a live server
is in `tools/e2e/license_client_e2e.js`.

## Troubleshooting
| Symptom | Cause |
|---|---|
| API returns `503 sg.server.misconfigured` | `SG_LICENSE_HMAC_KEY` / `SG_FIELD_ENCRYPTION_KEY` missing or < 16 chars in the Odoo process |
| API returns `400 sg.transport.https_required` | request arrived as plain HTTP. Fix the proxy (`X-Forwarded-Proto`, `proxy_mode`). Dev only: `ir.config_parameter secure_guard_license.allow_insecure_http = 1` |
| API returns `404 sg.tenant.unknown` | Tenant ID not set on any company, or client typo |
| Every API call is an Odoo 404/redirect to /web/database | no `db_name` / dbfilter |
| `429 sg.rate_limited` | too many failures from one IP. Limits: `secure_guard_license.rl.<name>` = `limit/window_seconds` (`activate_fail_ip`, `validate_fail_ip`, `token_ip`, `token_device`, `admin_fail_ip`) |
