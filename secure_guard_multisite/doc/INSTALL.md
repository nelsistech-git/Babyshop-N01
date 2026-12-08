# Install - secure_guard_multisite

Requires Odoo Community 17 with Phases 03-08 installed (`secure_guard_license`, `_network`, `_device`, `_browser`).

1. Add `odoo-addons` to `addons_path` (already done if earlier phases run).
2. `odoo-bin -d <db> -u base -i secure_guard_multisite --stop-after-init`
3. The install hook creates a **deployment profile** for every company that already has a Tenant ID, using
   `web.base.url` **only if it is already an https address**. Otherwise create it by hand:
   *Secure Guard > Configuration > Server & Tenant > New*.
4. **Behind a reverse proxy (nginx etc.) set `proxy_mode = True` in odoo.conf** and make the proxy send
   `X-Forwarded-For`. Without it every device appears with the proxy's private address. *Run diagnostics*
   on the deployment profile reports this ("Public IP observation").
5. Open the profile, press **Run diagnostics**, fix anything marked as a problem.
6. Press **Client configuration** (device owners only) and give the values to the installers:
   browser `sg-browser.config.json`, Windows `msiexec ... DEPLOYMENT=<id>`, macOS `configure --deployment <id>`.

Existing Phase 04-09 installations keep working: they are *unbound* until their next verified connection to
the server, which then binds them (see SECURITY.md).

## System parameters (optional)
| Key | Default | Meaning |
|---|---|---|
| `secure_guard_multisite.retention_days` | 180 (min 30) | ended connection rows older than this are deleted hourly |
| `secure_guard_multisite.gap_seconds` | 1800 | silence after which a connection row ends |
| `secure_guard_multisite.touch_seconds` | 300 | minimum interval between writes for one steady connection |
| `secure_guard_multisite.rl.identity` | `60/300` | identity requests per source address and tenant (count/seconds) |
| `secure_guard_multisite.allow_loopback_http` | unset | `1` = accept `http://localhost` as server address (development only) |

## Tests
```
python3 odoo-addons/secure_guard_multisite/tests/test_multisite_logic_standalone.py     # no Odoo needed
odoo-bin -d test_db -i secure_guard_multisite --test-tags /secure_guard_multisite --stop-after-init
```
