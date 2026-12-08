# Device API (Phase 06)

Base `/sg/api/v1`, header `X-SG-Tenant: <slug>`, `Authorization: Bearer <device token>` (see the licence API for
`/devices/auth/challenge` and `/devices/auth/token`). Errors use the common envelope `{"error":{"code","message",...}}`.
Full schemas: `shared/openapi/openapi.yaml`.

| Method / path | Allowed when | Notes |
|---|---|---|
| POST `/devices/register` | agent installation, any non-revoked state | body: fingerprint, device_name, os, os_version, app_version. Creates PENDING or refreshes the description. Never changes approval |
| GET `/devices/me` | every state, **including revoked** | `state`: unregistered / pending / approved / suspended / revoked. A revoked installation is told so and nothing more |
| POST `/devices/me/heartbeat` | approved | returns `policy_version` |
| POST `/devices/me/health` | approved | `collected_at` + numbers only; unknown fields -> 400 `sg.request.invalid`; duplicates idempotent |
| GET `/devices/me/policy?have_version=&have_not_after=` | approved | `{"policy": {key_id, signature, body}}` or `{"unchanged": true, "version": n}` |
| POST `/devices/me/policy/ack` | approved | `{"version": n}` must be a version issued to this computer |
| GET `/agent/updates/check?platform=&current=&channel=` | any non-revoked | signed release metadata or `{"update_available": false}` |
| GET `/agent/updates/download/<id>` | any non-revoked | `application/octet-stream`; published releases of the tenant only |

Error codes specific to this phase: `sg.device.wrong_product` (403: a Browser credential), `sg.device.not_registered` (409),
`sg.device.not_approved` (403, `details.state`), `sg.update.not_found` (404). Rate limits (per installation, overridable in
`ir.config_parameter` `secure_guard_device.rl.<name>` = `limit/seconds`): api 240/300, register 20/600, health 30/300,
updates 20/3600, download 6/3600.
Endpoints for notice, consent, telemetry batches, screenshots, commands and camera sessions are **not** routed in this phase.
