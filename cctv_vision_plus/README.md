# Smart CCTV - Vision AI Pack (cctv_vision_plus)

Odoo 17 addon, depends on `cctv_management`. Install after it: Apps > Update Apps List > install
"Smart CCTV - Vision AI Pack". New menu: **Smart CCTV > Vision AI**.

| Feature | Odoo side | AI-service side (ai_service_plugins/) |
|---|---|---|
| Container number (ISO 6346) | Container Gate Log, Watchlist, `POST /cctv/api/container` | `container_recognizer.py` (multi-frame vote) |
| Red-light / traffic | Traffic Violations, `POST /cctv/api/traffic_violation` | `red_light.py` (stop line + signal state) |
| Vehicle brand | extra columns on Vehicle Logs; `vehicle.brand/model/color` accepted by `/cctv/api/event` | your brand classifier -> push |
| Parking occupancy | Parking Occupancy, `POST /cctv/api/parking` | `parking_occupancy.py` |
| Meter reading | Meters, Meter Readings, `POST /cctv/api/meter_reading` | `meter_reader.py` (drum vote) |

## Setup
1. Camera form > AI capabilities: tick the new switches. For red-light, parking, container ROI and meter ROI fill
   **Vision Zones (JSON)** (pixels of the AI frame, default 640x360), e.g.
   `{"stop_line": [[100,300],[540,300]], "signal_roi": [600,20,40,90], "parking_slots": [[[10,10],[60,10],[60,50],[10,50]]]}`
2. Meters: Vision AI > Meters > create one per meter with the same `code` the service sends.
3. The AI service already pulls `/cctv/api/config`; each camera now carries `container_recognition`, `red_light`,
   `vehicle_brand`, `parking`, `meter_reading` blocks.
4. Copy `ai_service_plugins/` next to cctv_ai_service and call the `push_*` helpers (see its README).

## Snapshots and video clips on AI events (v1.1)
Why they were empty: a snapshot only arrived if the AI service sent `snapshot_base64`, and a clip only existed if a
MediaMTX playback server was configured. Now:
* **Snapshot** - if the AI service sends none, Odoo grabs one itself for every flagged event (and every container read).
  Set **Snapshot URL** on the camera (Hikvision `http://{ip}/ISAPI/Streaming/channels/101/picture`, Dahua
  `http://{ip}/cgi-bin/snapshot.cgi?channel=1`, go2rtc `.../api/frame.jpeg?src=cam01`) and press **Test Snapshot**.
  With no URL it uses `ffmpeg` on the Odoo server (RTSP). Switch off with system parameter `cctv_vision_plus.auto_snapshot` = False.
* **Clip** - three sources, in this order: stored in Odoo -> Google Drive -> playback server.
  The AI service can push the clip: `POST /cctv/api/event_clip {"event_id":..,"clip_base64":..}`, or send `clip_base64`
  inside `/cctv/api/event`, `/cctv/api/container`, `/cctv/api/traffic_violation`. `ai_service_plugins/clip_buffer.py`
  keeps a few seconds of frames and builds an H.264 MP4 with pre/post-roll (needs ffmpeg on the AI host).
* AI Event form: new "Snapshot & Video Clip" box with an inline player, a plain-English status that says exactly what is
  missing, **Capture Snapshot Now** and **Play Clip**; the AI Events list has a Clip column.
* Container reads now create an AI event, so they get the same snapshot / clip / Drive / review chain.
* A clip stored in Odoo is uploaded to Google Drive directly (no playback server needed).

## SRS features 03-08 completion (v1.2)
| SRS | Already in cctv_management | Added |
|---|---|---|
| 03 Visitors & in/out counting | footfall counts, visits, routes | **Visitor Statistics** (by site / department / day / hour), **Visitor Activity Report** (site x person type, stay time) |
| 04 Employee attendance | face punch, late arrival, working hours (hr.attendance) | **Early-departure** flag + minutes (cctv_face_attendance 1.1), **Daily Attendance Report** |
| 05 Employee activity | zones, idle / left-station, restricted area alerts | (unchanged) |
| 06 Fire & smoke | detection, alert, incident, escalation channels | location in alert and incident, responder task, **Acknowledge / On Site / All Clear** timeline, response-time metrics, auto-escalation of unacknowledged critical incidents |
| 07 Suspicious activity | behaviour alerts | correct incident category per behaviour (trespassing, unauthorized access, loitering, crowd, vandalism, safety...), incidents for loitering / fence climbing / crowd / after-hours without flooding (1 open incident per camera + type per 30 min) |
| 08 Incident management | state flow, assignee, notes | reference no. (INC/2026/00001), priority, evidence tab (snapshot, clip, attachments), investigation notes, root cause, corrective action, **action history**, response / resolution minutes, filters, pivot + graph reports. Closing needs resolution notes |

System parameters (Settings > Technical > System Parameters), all optional:
`cctv_vision_plus.incident_assignee` (user id that gets high / critical / emergency incidents automatically),
`cctv_vision_plus.escalate_after_minutes` (default 5), `cctv_vision_plus.auto_snapshot`, `cctv_vision_plus.container_dedupe_minutes`.

## Speed, tables and desks (v1.3, from the 'speed estimation', 'restaurant table' and 'desk status' reels)
| Feature | Odoo | AI-service helper | Endpoint |
|---|---|---|---|
| Vehicle speed | Speed Monitoring (hourly average, by lane / type / band green <60, yellow 60-100, red over limit), Speeding violations (one per vehicle pass, evidence only) | `speed_estimator.py` (perspective calibration, smoothing, lane, direction) | `POST /cctv/api/speed` |
| Restaurant / canteen tables | Table Board (Free / Occupied / Needs cleaning with timers), sessions, **Table Report** (stay time, turnover, wait for cleaning), alerts for "not cleaned for N min" and long stays | `table_monitor.py` (polygon count + debounce) | `POST /cctv/api/table_status` |
| Desk status | Workstation Board (Working / Idle / Phone / Absent / Detecting), history and **Desk Time Report**; absent / phone / idle for N minutes raises the existing left-station / phone-usage / idle events, so employee scoring keeps working | `workstation_status.py` | `POST /cctv/api/workstation_status` |

Setup: tick the new switches on the camera, then add the geometry to **Vision Zones (JSON)**:
`"speed_calibration": {"src": [[300,200],[420,200],[600,340],[100,340]], "road_width_m": 7.5, "road_length_m": 40}`
(top-left, top-right, bottom-right, bottom-left of a road rectangle you measured),
`"tables": [{"code":"T01","polygon":[[10,10],[90,10],[90,70],[10,70]],"seats":4}]`,
`"workstations": [{"code":"D01","polygon":[[...]]}]`. Tables and desks are created automatically the first time the service reports them.
Optional parameters: `cctv_vision_plus.speed_grace_kph`, `speed_band_low`, `speed_band_high`, `speed_keep_days`,
`table_clean_alert_minutes` (5), `table_long_stay_minutes` (90), `desk_absent_minutes` (10), `desk_phone_minutes` (3), `desk_idle_minutes` (15).
Speed accuracy depends entirely on the calibration: check it with a vehicle driven at a known speed before anyone relies on a Speeding row.

## Wall monitor, clips, camera AI tab, report, training (v1.4)
**Wall Monitors** (Smart CCTV > Wall Monitors): create one per TV / monitor, pick a camera grid or cameras, copy the **Monitor Link**
and open it on the TV browser (press *Full screen*, or start Chrome with `--kiosk <link>`). All cameras show in ONE grid with green / red boxes;
when AI puts a red mark on a camera the page switches that camera to full screen (several red cameras share the screen), shows a red banner with
the behaviour and place, optionally beeps (browsers need one click on *Enable sound* first), and returns to the grid after the hold time (default 25 s)
without a new red mark. It reads the same live data as the Live Monitor. No login: the link is the key, so treat it like a password; *New Link* cancels the old one.
Streams use each camera's MJPEG `stream_bridge_url`, like the Live Monitor. The Live Monitor itself already shows green / red boxes and a grid.
Boxes appear only when the AI service sends `bounding_box` + `frame_width/height` (the new endpoints accept `bbox`, `frame_w`, `frame_h`, `track_id`).

**Settings:** Settings > Smart CCTV > Vision AI has every value below (clips, snapshots, responder, escalation, speed bands, table and desk minutes).

**Video clip for events:** Odoo records post-event footage with ffmpeg from the camera RTSP address for every flagged event (red mark, fire, smoke, alert).
Events of one camera within 20 s share one clip. A clip pushed by the AI service (`/cctv/api/event_clip`, with pre-roll) or a playback server is better and replaces it.
Needs `ffmpeg` (and ideally `ffprobe`, to re-encode H.265 cameras) on the Odoo server; without it nothing is recorded and the event form says what is missing.
Parameters: `cctv_vision_plus.auto_clip` (True), `clip_seconds` (12), `clip_gap_seconds` (20), `clip_parallel` (4), `clip_max_delay_seconds` (90), `clip_all_events` (False: also record plain green detections - heavy).

**Camera form:** the AI switches you tick are listed on the new tab *AI Events & Tracking* with the latest 20 events (snapshot, red/green mark, clip button), plus buttons
Red marks, Clips and Tracked (24 h). **Smart CCTV > Event & Tracking Report:** gallery of snapshots, list, pivot and graph with filters (red, green, with clip, red but no clip, tracked).
Vehicle logs show their events with snapshot and clip.

**AI Training** (Smart CCTV > AI Training): review events as a gallery, press *Correct* or *False alarm* (or bulk-mark from any list), then *Export Dataset* gives a zip with
`images/<label>/<class>`, `labels.csv` and YOLO box files for the correct ones; false alarms are hard negatives for re-training. This collects and labels the data;
training the model itself still happens in your AI service. Snapshots may show faces / plates: keep the dataset under your privacy policy.

**Browser rules that bite:** if Odoo is opened over https, the camera `stream_bridge_url` must be https too (browsers block http pictures on an https page).
Install ffmpeg on the Odoo server with `apt install ffmpeg` (Ubuntu / Debian).

## Honest limits
* Check digits catch most OCR misreads but not all: "Check digit failed" rows go to a person.
* Red-light and helmet rows are **evidence for review**; nothing is fined or reported automatically.
* Plate, brand and container accuracy depend on camera angle, light and the models you run.
* Not run inside a live Odoo here: Python/XML/CSV were statically checked and the ISO 6346 logic unit-tested.
  Do a first install on a test database.

Author: Nelsis Tech - Nur Uddin Ahammed - https://www.nelsistech.com
* What was actually tested: ISO 6346, speed, table, desk, red-light, parking, meter and clip helpers (python `ai_service_plugins/test_plugins.py`);
  the wall monitor page in a simulated browser (`dev_tests/wall_page_check.js`: grid of 4 -> red mark -> only that camera full screen with banner -> back to grid after the hold);
  every view field, xml id, menu parent, selection value and base-module attribute used by the addons was cross-checked against the base code.
  Since then everything was also tested in a real Odoo 17 (install, upgrade, ORM flows, HTTP endpoints, permissions, real RTSP clip recording): see ../README_ALL.md and ../dev_tests.
  Not tested: real cameras / NVR and the real AI service, Odoo Enterprise, a TV browser, the Flutter app on a device.


## Wall Monitors - master screen with AI details (v1.8)
Smart CCTV > Wall Monitors > New. Pick cameras (a Live Monitor grid, a site, or hand-picked), copy the **Monitor Link**, open it on the TV.
* **Screen layout = Master screen**: all cameras on one page; beside each camera a dark AI panel shows AI state (running / not reporting / off),
  camera health, People / Vehicles / Red-mark counters, what is detected now, recognised names, number plates (make, colour, speed),
  the latest AI events (repeats collapsed to "x3"), today's events and red marks, footfall in/out/inside and queue length where those cameras exist.
* Click a camera name to enlarge it (its AI panel stays); click again or press Esc to go back. A red mark still takes over the screen (if enabled).
* **Show names and plates** can be turned off for public screens. The link has no login - treat it like a password; **New Link** rotates it.
* The slow part of the panel is cached for about 6 seconds per monitor, so many TVs do not load the database.
* Layout **Cameras only** keeps the old plain grid.
