# Application metrics

Task 113 exposes Prometheus text metrics at `GET /metrics`. It is disabled
(404) unless `METRICS_TOKEN` is configured. Use a long random secret and send
`Authorization: Bearer <token>` over HTTPS. Query-string tokens are rejected.
Keep this endpoint restricted to your monitoring network; never put the token
in frontend code. Responses use `Cache-Control: no-store`.

The exporter provides:

- `facelogin_http_requests_total`: completed responses by route template,
  bounded HTTP method, and status. Use `rate(...[5m])` for request rate.
- `facelogin_http_request_duration_seconds`: cumulative latency histogram,
  count and sum, measured until response headers (not streaming body completion).
- `facelogin_http_errors_total`: 5xx responses; divide its rate by request rate
  for server error rate.
- `facelogin_rate_limits_total`: 429 responses, including early limiter rejection.
- `facelogin_login_outcomes_total`: recorded password, face and passkey outcomes,
  counted before audit database persistence. Enrollment/registration events
  currently recorded by the login audit service are included; this is not a
  count of every challenge or HTTP authentication request.
- `facelogin_database_failures_total`: failures caught by transaction logging,
  database error handling, and readiness checks. Deduplicated within each
  request, not a count of all SQL statements or driver retries.
- `facelogin_face_model_loaded`: 0 before load or after load failure; 1 when
  the runtime service reports a loaded model. Scraping never loads the model.

Labels never contain usernames, user IDs, IPs, queries, request bodies,
credentials, images or embeddings. Unmatched URLs share the `unmatched`
label, preventing attacker-controlled URL cardinality. Scrape requests are
excluded from request metrics. Login and database metrics outside a Flask
application context are not recorded.

Counters are in memory, per app instance/process, thread-safe, and reset on
restart. There is no multiprocess aggregation: scrape each stable worker or
instance separately and aggregate in monitoring. A load-balanced scrape of
multiple workers is not an accurate combined counter. On Vercel/serverless,
short-lived instances make these counters unsuitable for durable totals;
use a platform telemetry collector for cross-instance retention. No new
external service or monitoring subscription is required by this change.
