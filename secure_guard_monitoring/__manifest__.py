# Phase 07 - authorised employee computer monitoring (server side).
{
    'name': 'Secure Guard - Monitoring & Policy',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Employee notice, per-computer monitoring permissions and activity events',
    'description': """
Receives the activity that the Secure Guard agents are allowed to report, and nothing else.

* Owner-controlled permission per computer and per category: application usage, website
  domains, active/idle time, login/logout, USB, network, security alerts (device health is the
  Phase 06 category). Everything is OFF until an owner turns it on.
* Employee notice: a numbered, immutable text; the agent shows it and the employee acknowledges
  it on the computer. No activity category is issued before a notice is published (and, by
  default, acknowledged).
* Signed policy carries the permitted categories, sampling settings, retention and the domains
  that must never be reported.
* Batch upload API with server-side authorisation, field whitelists, timestamp validation and
  duplicate prevention. No window titles, URL paths, keystrokes, messages, files or images.
* Nightly retention, tenant isolation by record rules, separate read role for activity data.
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_device', 'secure_guard_employee', 'secure_guard_network', 'hr'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron_data.xml',
        'views/notice_views.xml',
        'views/event_views.xml',
        'views/device_views.xml',
        'views/res_company_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
