# Secure Guard - Owner Dashboard: installation

Requires Odoo Community 17 and the Phase 03-08 addons (`secure_guard_capture` is a dependency).

1. Copy `secure_guard_reports` and `secure_guard_dashboard` next to the other addons (same `addons_path`).
2. Update first, then install:
   `odoo -d <db> -u secure_guard_license,secure_guard_device,secure_guard_monitoring --stop-after-init`
   `odoo -d <db> -i secure_guard_dashboard --stop-after-init`
   (installing the dashboard installs `secure_guard_reports`). Restart and hard-refresh the browser (assets).
3. Assign roles (Settings > Users > *Secure Guard*):

| Role | Sees | Can do |
|---|---|---|
| **Dashboard Owner** | whole company; implies Device Owner, Browser Users Manager, Licence Manager, Activity Viewer | approve / reject / suspend / resume / revoke, assign, change monitoring permissions, revoke browser sessions, manage licences, read dashboard audit |
| Dashboard Viewer | cards, computers, licences, sessions, alerts | nothing |
| + Activity Viewer | employee activity of the company | - |
| + Screenshot Reviewer (explicit, not implied) | screenshot records / viewer | - |
| **Team Lead** | computers + activity of employees in the departments he/she manages (and sub-departments) | nothing |
| **Employee** | only what was recorded about his/her own assigned computers | nothing |

A department is "managed" when the user's employee record is the department's *Manager*. A user's employee record is the `hr.employee` whose *Related User* is that user.
4. Menus: **Guard Dashboard > Owner Dashboard** (owners, viewers, team leads); **Guard Reports** (activity, inventory, sessions; also for Employee role).
5. Tests: `odoo -d <db> -i secure_guard_dashboard --test-tags /secure_guard_dashboard --stop-after-init`; no-Odoo checks: `python3 -I tools/validate_phase09.py`.
