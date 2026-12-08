# cctv_mobile_push (Odoo 17)
Sends Firebase (FCM HTTP v1) push notifications for new cctv.alert records to phones that
signed in to the Smart CCTV mobile app. Requires `cctv_management`. Uses `requests` and
`cryptography` (both already present in a normal Odoo install).

## Setup
1. Firebase console > create a project > Project settings > Service accounts > Generate new private key.
2. Odoo > Settings > Technical > System Parameters: create
   `cctv_mobile_push.service_account_json` = the whole JSON file contents.
   Optional: `cctv_mobile_push.min_severity` = low | medium | high (default) | critical.
3. Install the addon, add the same Firebase project's Android/iOS apps for the Flutter app.
Who gets pushes: users in group `group_cctv_operator` (security managers inherit it).
Test: in the app, menu > "Send test push".

## Ringtone behaviour
- Android: data-only push; the app shows a high-priority notification that plays the phone's
  ringtone and repeats until you tap/dismiss it (stops by itself after 60 s). It follows the phone's
  ringer volume and Do Not Disturb settings.
- iOS: plays the bundled `alert_ring.wav` once (iOS limits notification sounds to 30 s). Looping
  or breaking through silent mode needs Apple's Critical Alerts entitlement.
- Optional `cctv_mobile_push.ring` = 0 turns ringing off (normal notification sound).
