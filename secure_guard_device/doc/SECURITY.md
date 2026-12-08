# Security notes - secure_guard_device

* **Approval gate** server-side for every data endpoint; refusals logged. A computer can never approve itself: state changes happen only in `secure.guard.device._transition`, which checks the caller's group (`group_device_owner` for approve/reject/resume/revoke/reinstate, `group_device_manager` for suspend) and is not reachable from the API.
* **System fields** (state, presence, IP, versions, policy) cannot be written through the ORM by users (`PROTECTED` in `device.py`); devices are never deleted; the event log is append-only and hash-chained per computer (`Verify Log` on the form).
* **Tenant isolation**: global record rules on every model; every service lookup carries the tenant from the verified token; release download is filtered by company.
* **Untrusted input**: device names/OS are stripped of control characters and length-capped; health reports reject unknown keys, NaN/inf and out-of-range numbers; versions are strict `major.minor.patch`.
* **Updates**: server signs metadata with the tenant key; packages are magic-byte checked at upload (MSI / xar), published releases are immutable; the agent additionally verifies the OS code signature against its configured publisher.
* **Policy** cannot enable categories the agent build has no collector for (`PHASE6_CATEGORIES`), even if an owner later adds toggles.
* Rate limits per installation; throttle writes survive rolled-back requests.
* Not covered here: backup/restore (see deploy scripts), data-retention beyond health samples, MFA.
