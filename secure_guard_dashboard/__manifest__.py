# Phase 09 - owner management dashboard.
{
    'name': 'Secure Guard - Owner Dashboard',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Executive dashboard: computers, licences, sessions, alerts, employee activity, owner actions',
    'description': """
The owner's single page for Secure Guard.

* Cards: computers (total / online / offline / pending), licences (active / expired),
  browser sessions, security alerts - each opens the matching list (drill-down).
* Computers: name, employee, department, office, system, public IP seen by the server, last
  active, agent status, authorization status - with approve, reject, suspend, revoke, assign.
* Employee activity: application time, website domains, active/idle, login/logout history,
  device events, authorised screenshot records.
* Filters (date, employee, department, office, computer, application, category), charts,
  search, CSV export, and links to pivot / graph reports.
* Everything is read with the viewer's own rights: company isolation, Team Lead and Employee
  scoping apply. Every export, employee view and owner action is written to an audit log.
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_reports', 'secure_guard_capture', 'web'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron_data.xml',
        'views/dashboard_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'secure_guard_dashboard/static/src/dashboard/dashboard.scss',
            'secure_guard_dashboard/static/src/dashboard/dashboard.js',
            'secure_guard_dashboard/static/src/dashboard/dashboard.xml',
        ],
    },
    'installable': True,
    'application': False,
}
