# AI-service plugins for cctv_vision_plus
Pure-Python helpers, no Odoo needed. Put next to cctv_ai_service (`pip install requests opencv-python numpy`).
* `iso6346.py` + `container_recognizer.py`: normalise / repair / vote OCR text of container numbers
* `red_light.py`: signal colour from an ROI + stop-line crossing logic
* `parking_occupancy.py`: bay occupancy from vehicle boxes
* `meter_reader.py`: drum-digit voting
* `odoo_push.py`: `OdooVision(url, api_key).push_container / push_violation / push_parking / push_meter`

Wiring in the worker loop: read the camera's config block (`container_recognition`, `red_light`, `parking`,
`meter_reading`) from `/cctv/api/config`, run your detector/OCR, feed the helpers, call the `push_*` method.
Run the tests: `python test_plugins.py`

## Example worker (`example_worker.py`)
A complete, runnable loop that shows how to wire a detector to Odoo: it pulls its configuration from `/cctv/api/config`, reads a camera or video file,
detects (`detectors.py`) and tracks (`tracker.py`), and pushes **speed** (SpeedEstimator), **tables** (TableDebouncer), **desks** (DeskTracker), tracked events
(green boxes), **red** events for a polygon, and a pre/post-roll **clip** (ClipBuffer). `python example_worker.py -h` lists the options.
Detectors: `motion` (OpenCV background subtraction, no model; for tests and as a trigger - it cannot tell a person from a car and a person who stands still slowly fades away)
and `yolo` (Ultralytics, **not tested** here). Replace them with your own models; the push side stays the same. Container OCR, brand and face models are not included.
Tested end to end against a real Odoo with a synthetic video: see `../../dev_tests/e2e_ai_worker`.

