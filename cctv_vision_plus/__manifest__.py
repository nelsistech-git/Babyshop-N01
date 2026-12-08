# -*- coding: utf-8 -*-
{
    'name': 'Smart CCTV - Vision AI Pack',
    'version': '17.0.1.8.0',
    'category': 'Operations/Security',
    'summary': 'Container number recognition (ISO 6346), red-light/traffic violations, vehicle brand, '
               'parking occupancy and camera meter reading for Smart CCTV Management',
    'description': """
Smart CCTV - Vision AI Pack
===========================
Adds the analytics shown in the OpenViewer reel to cctv_management:

- Container Number Recognition: gate log with owner / serial / check digit / size-type (22G1, 45G1),
  ISO 6346 validation, auto-correction of OCR slips (O/0, I/1, S/5, B/8), duplicate suppression,
  watchlist (container no. or owner prefix) and review workflow
- Traffic violations: red-light running, wrong way, rider without helmet, speeding, illegal parking.
  Evidence + human confirmation only - nothing is fined automatically
- Vehicle brand / colour on the ANPR vehicle log (extends /cctv/api/event)
- Parking occupancy: free / occupied bays per camera, "parking full" alert, trend graph
- Meter reading: water/gas/electric drum counters read by camera, backwards / jump checks
- Incident management (SRS 08): reference numbers, priority, evidence (snapshot, clip, attachments), investigation notes, root cause / corrective action, action history, response-time and resolution-time tracking, reports
- Fire / smoke emergency (SRS 06): location in every alert, responder task, acknowledge / on-site / all-clear timeline, auto-escalation of unacknowledged critical incidents
- Suspicious-activity classification (SRS 07): correct incident type per behaviour, incident for loitering / unauthorized access / crowd / fence climbing without flooding
- Visitor statistics (SRS 03): location-wise and hourly visitor reports, visitor activity report
- Vehicle speed estimation (km/h per vehicle, speed bands, lanes, speeding violations, statistics)
- Table monitoring for restaurants / canteens (free, occupied, needs cleaning, timers, not-cleaned alerts, manager report)
- Workstation board (working / idle / phone / absent per desk, history, events into employee scoring)
- Wall Monitors (TV / monitor link): ONE master screen shows every camera with its AI details beside it (AI state, people / vehicle counts, recognised names, plates, latest events, today's totals, footfall, queue); click a camera to enlarge; a red AI mark switches that camera to full screen
- Automatic video clip for flagged events (Odoo records post-event footage with ffmpeg; a clip pushed by the AI service replaces it)
- AI events and tracking tab on every camera; Event & Tracking Report with snapshot and clip
- AI Training: label events correct / false alarm, export a dataset zip (images, labels.csv, YOLO files)
- New REST endpoints: /cctv/api/container, /cctv/api/traffic_violation, /cctv/api/parking, /cctv/api/meter_reading
- New camera switches + per-camera vision zones, delivered to the AI service through /cctv/api/config
""",
    'author': 'Nelsis Tech',
    'website': 'https://www.nelsistech.com',
    'maintainer': 'Nur Uddin Ahammed',
    'depends': ['cctv_management'],
    'data': [
        'security/ir.model.access.csv',
        'data/cctv_vision_data.xml',
        'data/cctv_incident_data.xml',
        'views/cctv_vision_views.xml',
        'views/cctv_incident_plus_views.xml',
        'views/cctv_vision_live_views.xml',
        'views/cctv_wall_training_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
