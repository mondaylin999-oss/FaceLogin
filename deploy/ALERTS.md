# Alert thresholds (task 120)

Versioned initial thresholds are in ALERTS.json. These are operational starting
points to calibrate against baseline traffic, not guarantees or automatic
remediation. Scope collection and delivery separately per production environment,
region and stable instance; never mix test/staging traffic into these alerts.

| Rule | Trigger | Sustained duration | Severity |
| --- | --- | --- | --- |
| Failed-login spike | In 5 minutes: >=100 attempts, >=50 failures, >=50% failures, and >=3x baseline failure rate | 5 minutes | Warning |
| Required face model unavailable | Model required by readiness policy but not loaded | 2 minutes | Critical |
| Face-engine failure burst | >=3 preload/frame-handler runtime failures in 5 minutes | Immediate | Warning |
| Database pool exhaustion | >=1 SQLAlchemy pool timeout in 5 minutes | Immediate | Critical |
| HTTP error-rate increase | >=100 eligible responses and >=5% 5xx in 5 minutes | 5 minutes | Critical |
| Face-image cleanup failure | >=1 failed scheduled run in the previous hour | Immediate | Warning |

Sources:

- Login attempts/failures: per-method counter increases of
  `facelogin_login_outcomes_total`. This is an operational abuse signal, not the
  controlled-authentication SLO. Registration/enrollment refusals may contribute
  because the audit service currently records them. Baseline multiple = current
  failures/minute divided by the greater of 1 failure/minute or the mean failure
  rate over the preceding 24 hours (excluding the current 5-minute window).
  Missing trustworthy baseline means unknown, not an assumed spike.
- Model loaded: `facelogin_face_model_loaded`; model required comes from the
  deployment's READINESS_REQUIRE_FACE_MODEL policy, not from user requests.
  Use model_required=0 when INCIDENT_SAFE_MODE is active, because readiness then
  preserves password/passkey traffic without requiring the face engine.
  Cold-start grace is the sustained two-minute duration. An optional unloaded
  model does not fire the required-model alert.
- Model failures: new `facelogin_face_engine_failures_total`. It counts preload
  failures and RuntimeError responses from face frame handlers, not quality
  rejections or uncertain matches. Startup-degraded JSON events are also useful
  when an instance exits before it can be scraped.
- Pool exhaustion: new `facelogin_database_pool_timeouts_total`, distinct from
  general `facelogin_database_failures_total`. Counts SQLAlchemy TimeoutError at
  the existing database boundaries, deduplicated per request. It does not claim
  to measure PostgreSQL's server connection count or every driver/network timeout.
- Error ratio: eligible product HTTP 5xx / all eligible product responses;
  use the route exclusions in SLOS.md. Take counter increases per instance before
  aggregating. This fast operational alert is distinct from the 30-day SLO.
- Cleanup: collect `cleanup.face_images.failed` / `cleanup.face_images.completed`
  JSON events or scheduler exit status. The existing purge CLI now emits these
  fixed events and exits unsuccessfully on uncaught failures without echoing raw
  errors. CLI process counters cannot provide durable job history. Enable this
  rule only when image retention and a cleanup schedule are configured. The
  purge service surfaces file-deletion errors instead of clearing their database
  references; the CLI rolls back on failure. Earlier filesystem deletions cannot
  be undone by that rollback, but their references can be safely retried.
  A missed
  run is not the same as a failed run; scheduler dead-man checks are separate.

## Evaluation, persistence and delivery

`services.alert_service.evaluate_alerts` accepts aggregate mappings keyed by rule
ID. Each sample supplies `window_seconds`, `age_seconds` (age of the collector's
measurement, not the oldest event), `hold_seconds`, and the condition fields in
ALERTS.json. Model flags use numeric 0/1; ratios use 0–1. Threshold conditions
are inclusive. Hold time is the continuous time all conditions have remained
true, computed and persisted by the collector; reset it on false or unknown
data. The evaluator itself is stateless and cannot verify supplied durations.

The result is inactive, pending, firing, or unknown. Missing measurements, wrong
window or age greater than 120 seconds are unknown, never healthy recovery.
Malformed measurements are rejected without echoing their contents. Results
contain only fixed rule IDs, severity and remediation, not submitted payloads.
Use a separate collection-health alert for persistent unknown states.

To run the evaluator from an existing collector, send aggregate JSON on stdin:
`flask --app app evaluate-alerts < aggregate-alerts.json`. It prints the safe
result list as JSON. Exit code 1 indicates firing rules, 2 indicates unknown or
invalid input, and 0 indicates only inactive/pending rules. Firing takes priority
over unknown when both occur. Input is capped at one million characters. This
command does not collect measurements, persist hold state, or send notifications.

No collector, recurring job, notification subscription or paging service is
installed or enabled by this task. A monitoring operator must collect durable
per-instance counters/job events, persist baseline and hold state, and connect
the evaluator to their delivery service. See METRICS.md for serverless and
multi-worker caveats. Deduplicate notifications by environment/region/rule and
group related incidents; an unknown result must not resolve a firing incident.
Require five continuously healthy minutes before sending a recovery notice.
Use explicit maintenance silences with an expiry, not target changes or
disabling authentication controls. Alert payloads must never contain usernames,
IPs, tokens, images, embeddings, raw SQL or exception messages.
