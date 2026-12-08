# Security notes - browser authentication (Phase 04)

## Credentials
* Passwords: **argon2id** (`argon2-cffi`); if the library is missing, **scrypt** (N=2^15) is used and
  upgraded to argon2id at the next successful sign-in. Hashes are self-describing. NFKC-normalised,
  max 256 chars verified / 128 chars settable (hash DoS guard). Plaintext is never stored or logged.
* Temporary passwords: 16 chars from a CSPRNG, no look-alike characters, valid 48 h, shown **once**
  in a dialog whose row is wiped on close and by a 15-minute cron.
* History: previous hashes are kept (default 5) to block reuse; the current password is always barred.
* MFA secret: AES-256-GCM encrypted (`SG_FIELD_ENCRYPTION_KEY`, AAD bound to the user id). TOTP RFC 6238,
  ±1 step drift, each time step usable once.
* Session/refresh/ticket tokens: 256-bit random, stored only as HMAC-SHA256 under a dedicated sub-key
  derived from `SG_LICENSE_HMAC_KEY` (domain `browser-token-hmac`). No new secret to deploy.
* The desktop holds no password and no permanent secret; tokens live in memory only.

## Attack handling
| Threat | Control |
|---|---|
| Brute force on an account | per-account counter in a sliding window → lock (default 5 / 15 min); alerts at 3 and at lock |
| Account enumeration | identical response and a dummy hash for unknown IDs; unknown IDs get the same counter and lock |
| Password spraying | failures per IP are counted across accounts → high-severity alert + per-IP rate limit |
| MFA guessing after a leaked password | the failure counter is **not** reset by a correct password, only by finished authentication; tickets allow 5 tries; wrong codes count toward lockout |
| Code replay | each TOTP time step is burned with a conditional UPDATE |
| Stolen refresh token | rotation + reuse detection: replay revokes the session and raises a high alert; refresh also needs the device token of the installation that owns the session |
| Stale permissions | every protected call re-checks account, grant, installation, licence |
| Typed-password-in-ID-field | unknown IDs are logged only if shaped like an ID; otherwise `(invalid format)` |
| Cross-tenant access | tenant comes from the authenticated device/headers, never the body; record rules on every model |
| Log tampering | login history is append-only at the ORM level; retention by SQL cron only |

## Known limits (be aware)
* An attacker who owns Odoo's database **and** both server secrets can decrypt MFA secrets. Keep the
  secrets in the environment/secret manager, never in the database or `odoo.conf`.
* Account lockout can be used to annoy a known user ID (the usual trade-off). Admins can unlock; the
  per-IP limit slows a single source.
* Refresh reuse detection treats a *lost refresh response* as theft (the user must sign in again).
* MFA is provisioned by an administrator (secret shown once). Self-service enrolment is not built.
* "Forgot password" does not e-mail anything; it creates a request administrators act on.
