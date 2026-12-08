# Licence API (`/sg/api/v1`)

HTTPS only. JSON in/out (UTF-8, max 16 KiB). `Content-Length` required on POST.
Every call except `/health` needs `X-SG-Tenant: <Tenant ID>`.
Errors: `{"error":{"code","message","request_id","details"?,"retry_after_seconds"?}}`; `5xx` bodies never contain internals.
All responses carry `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, HSTS and `X-Request-Id`.

| Scheme | How |
|---|---|
| serial | header `X-SG-License: <serial>` (case, hyphens and O/I/L look-alikes are normalised) |
| device token | `Authorization: Bearer sgt1....` from the challenge-response below, valid 15 min |
| admin key | `Authorization: Bearer <Odoo API key>` of a Licence Manager of that company |

## Endpoints
| Method / path | Auth | Purpose |
|---|---|---|
| `GET /health` | none | liveness, no tenant data |
| `GET /meta/server` | tenant | `{api_versions, tenant_slug, policy_key_id, min_client_versions?}` |
| `POST /license/validate` | serial | **validation**: is this serial usable? Consumes no seat |
| `POST /license/activate` | serial | **activation** + device registration |
| `POST /devices/auth/challenge` | tenant | `{device_id}` -> `{nonce, expires_in}` (60 s, single use) |
| `POST /devices/auth/token` | tenant | `{device_id, nonce, signature}` -> `{access_token, expires_in}` |
| `GET /license/lease` | device token | fresh signed lease |
| `GET /license/status` | device token | **status**; optional `X-SG-Fingerprint` header is verified |
| `POST /license/devices/register` | device token | **device registration / fingerprint verification** |
| `POST /license/renewal/verify` | device token | **renewal verification** |
| `POST /license/deactivate` | device token | **device deactivation** (frees the seat) |
| `POST /license/revoke` | admin key | **revocation** |

### `POST /license/activate`
Request body: `{"product":"browser|agent","fingerprint":"<64 hex>","public_key":"<b64 SPKI Ed25519>","device_name":"...","os":"...","os_version":"...","app_version":"1.0.0"}`
```json
200 {"device_id":"<32 hex install id>","tenant_slug":"acme-corp","tenant_public_key":"<b64 SPKI>",
     "lease":{"key_id":"...","signature":"<b64>","body":{"tenant":"acme-corp","device_id":"...","product":"browser",
     "license_type":"annual","issued_at":"2026-11-21T10:00:00Z","valid_until":"2027-11-21T23:59:59Z",
     "grace_until":"2027-12-05T23:59:59Z","version":1}}}
```
`signature` = Ed25519 over the canonical JSON of `body` (sorted keys, no whitespace, UTF-8) with the
tenant key whose public half is `tenant_public_key`. The first activation of a licence in `draft`
starts its term. Re-activating the same machine + product closes the previous activation and keeps
the seat (reinstall). Limits: devices (distinct machines), browser installs, agent installs.

### `POST /license/validate`
Body (optional fields): `{"product":"browser","fingerprint":"<64 hex>"}` ->
`{"valid":true,"state":"draft|active|suspended|expired|revoked","license_type","duration_days","expires_on",
"available":{"devices":n,"browser":n,"agent":n},"already_activated":true|false|null}`

### Device token
`nonce` is signed as UTF-8 text with the installation's Ed25519 private key; `signature` is base64.
Unknown device ids also receive a nonce (no enumeration); the token call then fails identically.
A device whose licence was **revoked** can still obtain a token, but only `/license/lease` (returns the
revoked error) and `/license/status` and `/license/deactivate` accept it.

### `GET /license/status`
```json
{"license":{"state":"active","type":"annual","starts_on":"2026-11-21","expires_on":"2027-11-21",
 "valid_until":"...","grace_until":"...","days_remaining":365,"offline_grace_days":14},
 "limits":{"devices":{"used":1,"max":25},"browser":{"used":1,"max":25},"agent":{"used":0,"max":25}},
 "activation":{"product":"browser","state":"active","activated_at":"...","last_validated_at":"..."},
 "device":{"name":"PC-01","state":"active","assigned":true}}
```
### `POST /license/devices/register`
`{"fingerprint":"<64 hex>","device_name":"..","os":"..","os_version":"..","app_version":".."}` -> `{device:{name,state,assigned,registered_at},activation:{product,state}}`.
A wrong fingerprint is `403 sg.device.fingerprint_mismatch` and is written to the licence log.

### `POST /license/renewal/verify`
`{"known_valid_until":"2027-11-21T23:59:59Z"}` -> `{renewed:false,state,valid_until}` or
`{renewed:true,state,valid_until,lease:{...}}` (a new lease is issued only when the term really is longer).

### `POST /license/revoke`
`{"license_id":"<32 hex Licence ID>","reason":"text"}` -> `{license_id,state:"revoked",revoked_activations:n}`.
Idempotent. The *Licence ID* (not the serial) is the non-secret identifier shown to managers
(developer mode) on the licence form. Revocation is permanent.

## Error codes
| HTTP | code | meaning |
|---|---|---|
| 400 | `sg.request.invalid` / `sg.transport.https_required` | bad body field / plain HTTP |
| 401 | `sg.license.invalid` | unknown serial, other tenant's serial, malformed serial (identical answers) |
| 401 | `sg.device.auth_failed` | bad/expired/replayed nonce, bad signature, bad/expired token, deactivated device |
| 401 / 403 | `sg.auth.invalid_api_key` / `sg.auth.forbidden` | admin key problems |
| 403 | `sg.license.suspended` / `revoked` / `expired` | licence state forbids the call |
| 403 | `sg.device.fingerprint_mismatch` / `sg.tenant.mismatch` | |
| 404 | `sg.tenant.unknown` / `sg.license.not_found` | |
| 409 | `sg.license.limit_reached` | `details.limit` = `devices` / `browser` / `agent` |
| 411/413/415 | `sg.request.invalid` / `too_large` | size / content-type |
| 429 | `sg.rate_limited` | `Retry-After` header and `retry_after_seconds` |
| 503 | `sg.server.misconfigured` | server secrets missing |

## Deviations from the Phase 01 draft
* Device tokens are Ed25519-signed by the tenant key with a domain-separation prefix so a token can never be mistaken for a lease.
* Unauthenticated `GET /health` and `GET /meta/server` live in this addon for now; they move to `secure_guard_api` in the API phase.
