# Dashboard security notes

* **No sudo on data.** `secure.guard.dashboard` queries run as the caller. Company isolation (global rules, phases 03-08) and employee/department scope (`secure_guard_reports` group rules) therefore bound every card, chart, list, drill-down and export. `.sudo()` is used only to read the display name of a record whose id a rights-checked query already returned.
* **Scope is in the database layer.** The same rules protect list views, pivots, graphs, the standard export and API calls - not only the dashboard. Rules: company-wide viewers `[(1,'=',1)]`; Team Lead `department_id in user.sg_scope_department_ids`; Employee `employee_id in user.sg_scope_employee_ids`. Scoped roles have read-only ACLs and no access to screenshots, camera, licences, browser sessions or logs.
* **Employee detail** is refused unless the employee is already visible to the caller; opening it is audited.
* **Screenshots**: the dashboard shows metadata only (time, computer, size, expiry, view count) and only to Screenshot Reviewers; pictures open in the Phase 08 audited viewer. Camera sessions are listed with requester, reason and result; nothing is streamed.
* **Owner actions** call the Phase 06 model methods, which re-check Owner/Manager role; reject/suspend/revoke use the existing mandatory-reason form. The UI hides actions the role lacks, but the server is the authority.
* **Filters** are whitelisted and typed server-side (positive integer ids, capped text, date range <= 92 days, sort keys limited to stored scalar columns). Nothing from the browser is ever concatenated into a domain or SQL.
* **Export**: GET `/sg/dashboard/export/<kind>`, authenticated session, same rules, 50,000-row cap, text cells starting with `= + - @` are neutralised (CSV formula injection), `Cache-Control: no-store`. Each export is audited (who, kind, row count, filters - never the data).
* **Audit log** `secure.guard.dashboard.audit`: append-only through the ORM, owner-readable, company-isolated, purged after 365 days by cron.
* **Rendering**: all values go through OWL `t-esc`; no `t-raw`, no `innerHTML`.
* Known limits: `sg_scope_*` fields on `res.users` are readable by other users (they reveal only which departments someone manages). Filters are kept in the browser's sessionStorage (no personal data). Dashboard views do not write to the Phase 07 sample/retention settings.
