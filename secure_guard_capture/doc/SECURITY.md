# Security - secure_guard_capture

| Concern | Control |
|---|---|
| Who may turn capture on | Company master switch (default off) AND per-computer toggle set by a Device Owner. A Manager can only reduce. |
| Employee knowledge | Published notice that names screenshots and camera sessions; both stay closed until it is acknowledged on that computer; a notification on the computer for every capture. |
| Policy integrity | Interval, size, quality, skip list and camera limit are in the Ed25519-signed policy; the agent verifies the signature, re-clamps every value and re-checks the notice gate itself. |
| Revoked / suspended computer | Server refuses uploads (403) and ends its camera sessions; the agent drops the policy, deletes queued pictures and ends any camera session locally, without waiting for a server message. |
| Picture storage | AES-256-GCM, key derived (HKDF) from `SG_FIELD_ENCRYPTION_KEY`, AAD binds company + computer + capture id, so a row cannot be replayed on another computer. Ciphertext field readable only by reviewers. |
| Picture access | Only *Screenshot Reviewer* of the same company, only through `/secure_guard/capture/screenshot/<id>` (no-store, nosniff, CSP, sandbox). Each viewing is audited first. |
| Retention | Per company (default 30 days); hourly purge writes one audit entry per run. Owner + reviewer can delete on demand (audited). |
| Camera consent | The server only OFFERS a signed request (requester name, reason, limit, 10-minute lifetime). The session becomes active only when the employee presses Allow on the computer (Decline is the default button) and the server confirms. No code path starts a session otherwise; the state table is shared and tested in Python, C# and Swift. |
| Camera visibility | Always-on-top red bar for the whole session with remaining time and an End button; employee or administrator can end at any time; time limit enforced on the computer and, with a 60 s grace, by the server. |
| Evidence | Hash-chained, append-only capture audit log per company (who requested/allowed/ended, when, from which IP/account); camera session rows are never deleted; the administrator name is a snapshot. |
| Upload hardening | 700 KB body limit, JPEG structure walk, declared size and SHA-256 must match, trigger must be `scheduled`, time window, frequency and daily cap, duplicate detection, per-device rate limit. |

Known limits: this phase carries **no camera media** (see PHASE-08-REPORT.md). Screenshots show whatever is on screen, including content a skip-list cannot anticipate; keep the interval long, the list current and retention short.
