# Phase 08 - centralised monitoring permission management: screenshots and camera sessions.
{
    'name': 'Secure Guard - Screenshots & Camera Permissions',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Owner-controlled, disclosed screen capture and consent-based camera sessions',
    'description': """
Completes the per-computer permission model of the platform.

* Screenshots: the owner enables capture per computer; frequency, size, quality and the programs
  that suppress a capture come from the signed policy. Pictures are encrypted at rest, kept for a
  company-defined time, readable only by a dedicated reviewer role and every view is logged.
* Camera: never covert. An owner asks for a session with a written reason; the employee sees who
  asks and why, and must say yes on the computer; a visible indicator shows while it runs; the
  employee or an administrator can end it at any time. Start, end, requester and consent are
  written to an append-only, hash-chained audit log.
* Revoking or suspending a computer ends any camera session and stops uploads at once; the agent
  also discards its queue.
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_monitoring', 'mail'],
    'external_dependencies': {'python': ['cryptography']},
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron_data.xml',
        'views/res_company_views.xml',
        'views/device_views.xml',
        'views/screenshot_views.xml',
        'views/camera_views.xml',
        'views/audit_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
