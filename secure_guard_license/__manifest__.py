# Phase 03 - licence and serial key management.
{
    'name': 'Secure Guard - Licensing',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Serial keys, activations, device limits, signed leases and the licence API',
    'description': """
Centralised licence management for Secure Browser and the PC Monitoring Agent.

* Cryptographically random serials, stored only as a keyed hash
* Trial / monthly / annual / custom enterprise plans with device, browser and agent limits
* Activation, suspension, renewal, revocation and expiry with a tamper-evident event log
* Device fingerprint verification and per-installation Ed25519 identity
* Signed offline-capable leases and a rate-limited REST API at /sg/api/v1
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_security', 'secure_guard_audit', 'mail', 'hr'],
    'external_dependencies': {'python': ['cryptography']},
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/license_plan_data.xml',
        'data/ir_cron_data.xml',
        'views/license_plan_views.xml',
        'views/license_views.xml',
        'views/activation_device_log_views.xml',
        'views/wizard_views.xml',
        'views/dashboard_views.xml',
        'views/res_company_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
