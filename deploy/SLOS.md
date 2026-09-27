# Service-level objectives (task 119)

These are initial engineering targets, not a contractual SLA or a claim of
current production performance. The versioned definitions are in SLOS.json.
Evaluate a rolling 30-day window, separately for each production environment
and deployment region; do not combine staging/test traffic with production.

| Objective | Target | Bad-event budget |
| --- | --- | --- |
| External readiness availability | 99.5% of scheduled probes succeed | 0.5% of probes; about 216 minutes per 30 days at uniform sampling |
| Web response latency | 95% within 0.5 seconds | 5% of eligible responses |
| Face frame processing latency | 95% within 2.5 seconds | 5% of processed frames |
| Server error rate | At most 1% HTTP 5xx | 1% of eligible responses |
| Controlled authentication success | 99% complete within 10 seconds | 1% of valid controlled attempts |

## Measurement and scope

Availability requires an external collector probing HTTPS `/api/ready` every
60 seconds with a five-second deadline, counting DNS/TLS/network failures and
non-200 responses as bad. Include deployments and cold starts. Do not exclude
maintenance retroactively. Internal request counters cannot observe an instance
that never answers. Track monitoring coverage separately: a collector outage
is unknown, not application success. Probe failure and absence of a probe are
different conditions.

Eligible product routes are matched application routes except `/api/live`,
`/api/ready`, `/api/health`, `/metrics`, `/diagnostics`, and Flask static routes.
Exclude unmatched URLs from these request-based objectives. Include expected
4xx refusals (invalid credentials, CSRF, rate limits) in the server-error-rate
denominator, but never treat them as successful logins. These request-based
targets do not replace external availability.

For web latency, additionally exclude `/api/face/register` and `/api/face/login`,
which are measured by the separate face objective. Compute good events from
the cumulative `le="0.5"` HTTP duration bucket and total from its count. This
is time until response headers, not page rendering or full download time.
For face latency, use the `le="2.5"` processing bucket and count for both fixed
operations. Include rejected frames, model initialization and persistence;
this is handler wall time, not inference-only latency.

For server error rate, total is the eligible `facelogin_http_requests_total`
increase; bad is its 5xx increase. Good = total minus bad. Aggregate counter
increases per instance before combining instances; never subtract summed raw
snapshots across restarts. Preserve route scope consistently across numerator
and denominator.

Authentication uses controlled, known-valid attempts for enabled methods,
completing login and a protected-page check within ten seconds. Use dedicated
test accounts and isolated monitoring sessions; no production user credentials,
images, embeddings or tokens belong in metric labels or reports. Face checks
require a privacy-safe controlled test mechanism. Report method-specific results
as well as the aggregate to avoid hiding a broken method behind password traffic.
Wrong credentials, lockouts and intentional refusal must not be reclassified as
valid attempts after observing their outcome. The collector fixes eligibility
before each attempt. Infrastructure failures and timeouts of eligible attempts
are bad events.

The existing `facelogin_login_outcomes_total` includes enrollment events and
expected refusals, so its success fraction is a product diagnostic, not this SLO.
**External availability and controlled-authentication collectors are measurement
requirements, not installed by this task.** Until those data exist, their
objectives are unknown. Other objectives can use the protected metrics exporter
with a durable per-instance collector. See METRICS.md for serverless and
multi-worker limitations; load-balanced scraping alone is insufficient.

## Evaluation and error budgets

`services.slo_service.evaluate_slos` is an offline, dependency-free evaluator of
aggregate counts, not a running monitor. Supply a mapping keyed by objective ID;
each value contains `good`, `total`, `window_days: 30`, and `coverage` (0–1).
Collectors must calculate these correctly for the scope above. Coverage is the
fraction of the window with trustworthy collection; it is not the good-event ratio.
The evaluator requires at least 95% coverage and the definition's minimum sample
count (1,000 availability probes, 100 events for other objectives). Insufficient
data are unknown; invalid counts are rejected. It does not ingest credentials,
request traces, images or account-level records.

Good ratio = good / total. Budget = total × (1 − target). Consumed budget =
bad / budget. Negative remaining budget means the objective is breached.
No-traffic windows do not prove reliability. Revisit initial targets and sample
minimums after a complete baseline window, using measured capacity and product
requirements; version changes and do not silently loosen targets during incidents.
Review results weekly and at deployment decisions. When a budget is exhausted,
prioritize reliability investigation and remediation. Paging thresholds and
automation are intentionally separate (task 120), not enabled here.
