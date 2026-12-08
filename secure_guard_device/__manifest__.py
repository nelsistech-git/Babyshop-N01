# Phase 06 - registration and authorisation of company computers (agent side of the platform).
{
    'name': 'Secure Guard - Devices',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Computer registration, owner approval, signed policy and agent updates',
    'description': """
Registers every company computer that runs the Secure Guard agent and lets the owner decide
what it may do.

* A computer appears as *Pending* when its agent first registers; nothing is accepted from it
  except its description until an owner approves it
* Owner actions: approve, reject, suspend, resume, revoke, reinstate, assign employee and office
* Device record: ID, name, OS, fingerprint, employee, department, office, public IP seen by the
  server, registration time, last connection, agent version and approval status
* Signed per-device policy (Ed25519, tenant key), device health samples with retention
* Signed agent release metadata and package download for automatic update
* Tamper-evident event log; every refusal of an unapproved computer is recorded
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_license', 'secure_guard_network', 'mail', 'hr'],
    'external_dependencies': {'python': ['cryptography']},
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/sequence_data.xml',
        'data/ir_cron_data.xml',
        'views/device_views.xml',
        'views/log_health_views.xml',
        'views/release_views.xml',
        'views/wizard_views.xml',
        'views/res_company_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
