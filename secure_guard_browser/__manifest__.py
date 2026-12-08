# Phase 04 - Odoo-controlled browser user authentication.
{
    'name': 'Secure Guard - Browser Users & Sessions',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Browser user accounts, temporary passwords, MFA, sessions, login history and alerts',
    'description': """
Odoo-controlled authentication for the Secure Browser launcher.

* Browser User IDs linked to employees, companies and authorised devices
* One-time temporary passwords, forced change on first sign-in, reset, suspend, disable
* Argon2id password hashing, lockout, password history and policy, optional TOTP MFA
* Opaque, hashed, rotating session tokens with idle and absolute expiry; revocation from Odoo
* Login history, security alerts, and the REST API under /sg/api/v1/browser
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_device', 'secure_guard_license', 'mail', 'hr'],
    'external_dependencies': {'python': ['cryptography']},
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron_data.xml',
        'views/user_views.xml',
        'views/session_alert_views.xml',
        'views/policy_config_views.xml',
        'views/wizard_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
