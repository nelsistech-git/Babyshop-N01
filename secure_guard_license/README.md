# Secure Guard - Licensing (`secure_guard_license`)

Odoo Community 17 addon for centralised licence management of the Secure Browser and the PC
Monitoring Agent (Phase 03).

| Area | What you get |
|---|---|
| Serial keys | 160-bit CSPRNG serials, stored only as an HMAC-SHA256; shown once at generation |
| Plans | Trial, Monthly, Annual, Custom Enterprise; duration, device / browser / agent limits, offline grace |
| Lifecycle | generate -> activate -> suspend / resume -> renew -> revoke, nightly expiry, re-issue of a leaked serial |
| Installations | per-installation Ed25519 identity, device fingerprint verification, full activation history |
| Leases | Ed25519-signed, tenant-keyed leases that the Phase 02 browser verifies offline |
| API | `/sg/api/v1/...` (see `doc/API.md`) with rate limiting, tenant isolation, HTTPS enforcement |
| UI | Dashboard, Generate License, Active / Expired / Suspended lists, Activation History, Device Assignment, Event Log, Plans |
| Audit | immutable, hash-chained per-licence event log with an integrity check button |

Documents: `doc/INSTALL.md`, `doc/API.md`, `doc/SECURITY.md`.
Models (all `secure.guard.*`): `license`, `license.plan`, `license.activation`, `license.device`,
`license.log`; internal helpers `license.service`, `license.throttle`, three wizards, one dashboard.

Roles: **Licence Manager** (everything) and **Licence Viewer** (read only). Both are filtered to the
user's allowed companies by record rules; the company is the tenant.
