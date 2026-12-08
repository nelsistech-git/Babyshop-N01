# Install - secure_guard_monitoring

1. Copy `secure_guard_monitoring` next to the other `secure_guard_*` addons. Requires the Phase 06 modules (`secure_guard_device`, `secure_guard_network`), `secure_guard_employee` and `hr`.
2. Install **Secure Guard - Monitoring & Policy**. No data migration: new tables only. The Phase 06 computer form gains a **Monitoring** tab.
3. **Before enabling anything**: Secure Guard > Configuration > **Employee Notice** - review the text (a sensible default is provided), add who employees can ask, **Publish**.
   A published notice cannot be edited; a new version must be acknowledged again on every computer. Have HR/legal review the text for your country.
4. Company > Secure Guard tab > *Employee monitoring*: retention (default 90 days), "employee must acknowledge" (default on), sampling interval (15 s), idle threshold (300 s),
   and **Never report these websites** (banks, health, webmail ...).
5. Roles: **Device Owner** turns categories on (and has the new *Activity Viewer* role); **Device Manager** can only turn them off ("Stop all activity reporting");
   **Activity Viewer** is the only read access to activity data - give it to as few people as possible.
6. Per computer: Computers > open > Monitoring tab > tick the categories. The agent receives the new signed policy at its next poll (~1 min). Nothing starts before the employee acknowledges the notice.
7. Menus: Secure Guard > Monitoring > Application Usage / Website Domains / Active-Idle Time / Events and Alerts (list, pivot, graph; group by employee, department, office, device).
8. Tests (needs a test database): `odoo -d test -i secure_guard_monitoring --test-tags /secure_guard_monitoring --stop-after-init`.
   Without Odoo: `python3 odoo-addons/secure_guard_monitoring/tests/test_monitor_logic_standalone.py`.

Uninstalling the module deletes its own audit lines (`monitoring_changed`, `notice_acknowledged`, `events_refused`) from the device log: export them first.
