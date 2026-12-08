# Install - secure_guard_capture (Phase 08)

Requires `secure_guard_monitoring` (Phase 07), `secure_guard_device` and `mail`.

1. **Server secret first.** Screenshots are stored encrypted. Set `SG_FIELD_ENCRYPTION_KEY` (the same secret the licence module already uses; at least 32 random bytes) in the Odoo process environment. Without it uploads are refused - a picture is never stored in clear.
2. Copy `secure_guard_capture` next to the other `secure_guard_*` addons and install **Secure Guard - Screen Capture & Camera Sessions**. New tables only.
3. **Publish the employee notice** (Phase 07: Secure Guard > Configuration > Employee Notice). The default text now describes screenshots and camera sessions; have HR/legal review it. Screen capture and camera stay closed on every computer until the employee has acknowledged the current notice.
4. **Company switches (both OFF by default)**: Company > Secure Guard tab > *Screen capture* / *Camera sessions*. Set the default and minimum interval, picture size/quality, daily cap per computer, **retention days** (default 30) and the programs that are never captured (password managers are listed by default).
5. **Roles.** *Device Owner* may enable screenshots/camera for a computer and request a camera session. *Device Manager* can only switch things OFF and end a running session. **Screenshot Reviewer** is a separate role that is *not* implied by Device Owner: grant it explicitly (Settings > Users) to the few people who may look at pictures.
6. Per computer: Computers > open > **Screen & camera** tab > tick *Screen capture allowed* (+ optional interval) and/or *Camera sessions may be requested*. The agent receives the new signed policy at its next poll (~1 min).
7. Review: Secure Guard > Monitoring > **Screenshots** (opens each picture through an audited viewer), **Camera Sessions**, **Capture Audit Log** (with *Verify Audit Log*, which re-checks the hash chain).
8. Cron jobs: hourly screenshot retention purge, 5-minute camera maintenance (expires unanswered requests, closes sessions the computer never reported).
9. Tests (needs a test database): `odoo -d test -i secure_guard_capture --test-tags /secure_guard_capture --stop-after-init`. Without Odoo: `python3 -I odoo-addons/secure_guard_capture/tests/test_capture_logic_standalone.py`.

Uninstalling removes all stored screenshots, camera session records and capture audit rows: export the audit log first.
