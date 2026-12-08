# Phase 06 - offices (named locations with their public address ranges).
{
    'name': 'Secure Guard - Network & Offices',
    'version': '17.0.1.0.0',
    'category': 'Security',
    'license': 'LGPL-3',
    'summary': 'Offices and their public address ranges, used to place devices',
    'description': """
Offices (name, code, city, country, public address ranges) for Secure Guard devices.

* Phase 06: the office master data and the address-range matching used to *suggest* an office
  for a device from the public IP the server observed. A suggestion is never applied automatically.
* Later phases add connection history and the optional VPN-gateway settings.
""",
    'author': 'Secure Browser Project',
    'depends': ['secure_guard_employee'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/office_views.xml',
    ],
    'installable': True,
    'application': False,
}
