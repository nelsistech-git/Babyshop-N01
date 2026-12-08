# Browser authentication API (v1)

Base: `https://<odoo>/sg/api/v1`. Every call sends `X-SG-Tenant: <company slug>`. Errors use the
common envelope `{"error": {"code", "message", "request_id", "details?", "retry_after_seconds?"}}`.
Machine-readable contract: `shared/openapi/openapi.yaml`.

Two credentials exist. The **device token** (from the licence API challenge/response) proves
*which installation* is calling. The **user access token** (`sgu1a_…`, 15 min) proves *who is signed in*.

| Endpoint | Credential | Purpose |
|---|---|---|
| `POST /browser/auth/login` | device | `{user_id, password}` → `ok` \| `mfa_required` \| `password_change_required` |
| `POST /browser/auth/mfa/verify` | device | `{mfa_ticket, code}` → next step |
| `POST /browser/auth/password/change` | device | `{change_ticket, new_password}` → session |
| `POST /browser/auth/password/forgot` | device | always `202 {cooldown_seconds}`; admins see a request |
| `POST /browser/auth/refresh` | device **+** refresh token | rotate tokens |
| `POST /browser/auth/logout` | user | idempotent, silent |
| `GET /browser/session/status` | user | still valid? (does not extend idle timer) |
| `POST /browser/session/heartbeat` | user | user activity (extends idle timer) |
| `GET /browser/config` | user | `{erp_url, homepage, idle_timeout_seconds}` |

## Sign-in sequence
`login` → (`mfa/verify` if the user has MFA) → (`password/change` if the password is temporary,
reset, or older than the policy) → `ok` with a session. MFA always comes **before** a password change.

## Errors that matter
| Code | HTTP | Meaning |
|---|---|---|
| `sg.auth.invalid_credentials` | 401 | wrong password **or** unknown ID (identical) |
| `sg.auth.locked` | 423 | too many failures; `Retry-After` set. Unknown IDs lock the same way |
| `sg.auth.disabled` | 403 | correct password, account suspended/disabled (`details.reason`) |
| `sg.device.not_authorised` | 403 | correct password, device not granted to this user |
| `sg.auth.password_expired` | 403 | temporary password unused too long; admin must reset |
| `sg.auth.password_policy` | 422 | `details.violations[]`; ticket stays valid for a retry |
| `sg.auth.mfa_invalid` / `mfa_expired` / `ticket_expired` | 401 | |
| `sg.auth.token_expired` | 401 | access token expired: **refresh and retry** |
| `sg.auth.session_invalid` | 401 | `details.reason`: `revoked`, `expired`, `idle`, `blocked`, `device_revoked`, `device_unassigned`, `license`, `reuse`, `closed`, `invalid`. **Lock the launcher.** |
| `sg.browser.not_configured` | 409 | no Browser Configuration for the company |
| `sg.license.*` | 403 | licence suspended/expired/revoked (Phase 03 codes) |

The order of checks is part of the contract: the account state, device grant and licence are
only evaluated **after** the password is correct, so they cannot be probed anonymously.

## Enforcement on every protected call
Session `active` · before hard expiry · inside idle timeout · user `active` · installation `active` ·
device still granted · licence usable · tenant matches. A failure closes the session and returns
`session_invalid`, so suspending a user or revoking a session takes effect on the **next request**,
without waiting for any cron.


## Phase 05: `GET /browser/config`
Response adds `policy` (see `shared/openapi/openapi.yaml#/components/schemas/BrowserPolicy`). All values come from `secure.guard.browser.config` (Browser > Configuration > Browser Configuration form). Domain lists are normalised (lower-case, no `*.`), validated and de-duplicated server-side.
