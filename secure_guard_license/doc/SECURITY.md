# Security notes - licensing

| Requirement | Implementation | Test |
|---|---|---|
| Cryptographically secure serials | `secrets.token_bytes`, 32 Crockford-base32 symbols = 160 bits, unbiased mapping | `TestCrypto.test_serial_*` |
| Never store / expose serials | only `HMAC-SHA256(key, serial)` stored; masked display name; plaintext returned once from `generate()`; wizard text erased on close and by a 15-minute cron; never logged | `test_generate_unique_serials_and_hash_only_storage`, API tests assert no response contains the serial or hash |
| No duplication | uniqueness check on the hash + SQL `UNIQUE` backstop | `test_hash_collision_is_blocked_by_database` |
| No secrets in API responses | responses are built field-by-field; every API test scans bodies for `serial_hash`, `private`, `fingerprint_hash`, `password` | `TestLicenseApi.call` |
| Tenant isolation | tenant from header, serial/token lookups always carry the company; record rules on every model; per-tenant signing keys; cross-tenant calls answer exactly like "not found" | `TestAccessAndTenancy`, `test_two_tenants_cannot_touch_each_other` |
| Signing key protection | Ed25519 key per tenant, AES-256-GCM sealed under `SG_FIELD_ENCRYPTION_KEY`, bound to the company id (AAD); field readable only by Settings group via ORM, never in a view; never rotates automatically | `test_signing_key_created_once_encrypted_and_roundtrips` |
| Device identity | each installation owns an Ed25519 key; challenge-response with 60 s single-use nonce consumed atomically; 15 min token; revocation takes effect immediately because the activation is checked on every call | `test_challenge_response_and_replay`, `test_nonce_replay_and_wrong_signature` |
| Fingerprint verification | client fingerprint stored as keyed hash, compared in constant time, mismatches logged | `test_fingerprint_verification` |
| Rate limiting | per-IP failure counters (activate / validate / admin) and per-IP / per-device auth counters, persisted in their own transaction so a rolled-back request still counts; nginx `limit_req` is the first line | `test_rate_limiting_*`, live e2e |
| HTTPS | non-HTTPS requests refused unless an explicit dev parameter is set; HSTS; `no-store` | `test_https_is_required` |
| Fail closed | missing/short secrets => `503`, never a weaker fallback | `test_missing_server_secret_fails_closed_*` |
| Audit | immutable, per-licence SHA-256 hash chain; ORM rejects write/delete; database tampering detected by *Verify Log* | `test_log_is_immutable_chained_and_tamper_evident` |
| RBAC | Licence Manager / Viewer; state-changing methods re-check the group server-side; protected fields not writable through the ORM | `test_roles`, `test_protected_fields_*` |
| No backdoor | no master serial or universal password exists; every serial is random and bound to one company | - |

## Known limits (be aware)
* **Lease lifetime.** `valid_until` is the licence expiry (what the Phase 02 client expects). A suspended or
  revoked licence therefore stops an *offline* installation only when it next reaches the server
  (the client already treats the server's `suspended/revoked` answer as authoritative). If you need a
  harder bound, shorten leases in a later phase together with the client.
* **Throttle table** is per Odoo database; behind several Odoo workers it is shared via PostgreSQL, which is
  correct but adds a write per failed attempt. nginx remains the volumetric defence.
* **Plain-text serial exposure window.** Between generation and closing the dialog the serial exists in the
  transient wizard row (<= 15 min). Anyone with DB access in that window could read it.
* **Secrets backup.** `SG_LICENSE_HMAC_KEY` and `SG_FIELD_ENCRYPTION_KEY` are not recoverable from the database.
* Employee assignment requires HR rights; no data from `hr.employee` is exposed through the API beyond a boolean.
