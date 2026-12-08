# Phase 09 - reports menu and per-employee / per-department data scoping.
{
    'name': 'Secure Guard - Reports & Scoped Access',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Reports menu plus roles that only see their own department or their own activity',
    'description': """
Adds the data-scoping layer used by the owner dashboard and the reports.

* Team Lead: sees computers and activity of the employees in the departments he or she manages,
  and nobody else's. No screenshots, no administration.
* Employee: sees only the activity recorded about his or her own assigned computers.
* Company-wide viewers (Device Viewer, Activity Viewer, Device Owner) are unchanged.
* Scoping is done with ordinary record rules, so it applies to every list, pivot, graph, export
  and API call, not only to the dashboard.
* Reports menu: activity reports of the monitoring module, device inventory, browser sessions.
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_monitoring', 'secure_guard_browser', 'hr'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/report_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
