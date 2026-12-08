# Security notes - secure_guard_monitoring

* **Authorisation is server-side and per event.** An agent's claim that a category is enabled is never trusted: `device._monitor_enabled_options()` combines the owner's toggle, a published notice and the acknowledgement on every upload.
* **Closed schemas.** `monitor_logic.SCHEMAS` lists every accepted field. Unknown fields reject the event. A test fails if a field name suggests private content.
* **No content fields**: no window titles, URL paths/queries, keystrokes, clipboard, files, images, audio. Domains are reduced to host names on the computer and checked again here; IP literals, single labels and internal suffixes are refused.
* **Exclusions** are enforced on the device, in the signed policy and on the server.
* **Tenant isolation**: global record rules on all six models; the device row (company) decides; the controller resolves the tenant from the device token, never from the body.
* **Least privilege**: reading activity data needs the *Activity Viewer* role (not implied by Manager or Viewer). Events are written only by the service (`write` raises for users); acknowledgements and published notices are immutable.
* **Owner decides, manager reduces**: enabling a category needs Owner; any change is written to the hash-chained device log.
* **Replay / duplicates**: unique `(device_id, event_uid)`; a race is resolved per event with a savepoint. Rate limit 60 batches / 5 min / installation.
* **Time**: events more than 5 minutes ahead (including their duration) or older than 14 days are rejected.
* **Retention**: nightly SQL delete per company; shown to employees.
* **Not covered here**: encryption of the database at rest and backups (deployment), legal basis and works-council/consent requirements of your jurisdiction (your responsibility - the notice and acknowledgement are tools, not legal advice).
