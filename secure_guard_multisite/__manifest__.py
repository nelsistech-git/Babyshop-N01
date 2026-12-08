# Phase 10 - multi-office, multi-network and Odoo server configuration.
{
    'name': 'Secure Guard - Multi-Office & Server Configuration',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Server binding, office-wise devices, connection history, VPN gateways, reassignment',
    'description': """
Makes one Odoo deployment the single, provable home of its browsers and agents.

* Deployment profile per company: server URL, tenant, immutable deployment ID, authorised
  successor addresses; a signed server identity endpoint the installed software verifies
* Client configuration export (browser, Windows agent, macOS agent) that already names the
  expected deployment, so an installation can never be pointed at another company's server
* Connection history (public IP as seen by this server, local IP when the agent reports it,
  office, status) with retention
* Office-wise device management, approved VPN gateway records with static egress addresses
  (verification only: this product never changes or hides an IP address)
* Authorised reassignment of computers (office, employee) and of licensed devices between
  licences of the same company, with an append-only history
* Connection diagnostics for the server and for each computer
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_license', 'secure_guard_network', 'secure_guard_device',
                'secure_guard_browser', 'mail', 'hr'],
    'external_dependencies': {'python': ['cryptography']},
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron_data.xml',
        'views/deployment_views.xml',
        'views/vpn_gateway_views.xml',
        'views/connection_views.xml',
        'views/wizard_views.xml',          # defines actions the device view button uses: must load first
        'views/office_device_views.xml',
        'views/menus.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
