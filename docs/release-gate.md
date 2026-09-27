# Stop promotion on failed checks (task 140)

Task 140 permits rollback **or stopping promotion**. This implementation chooses
the latter: both provider build commands run `verify/release_gate.py` first and
chain all subsequent commands with `&&`. A nonzero verdict prevents a successful
build. It never restores files, reverses SQL migrations, invokes provider APIs,
or changes the currently running application itself.

**New builds are blocked by default**, including Vercel previews. There is no
missing-report or disabled-flag bypass. This is a build-time gate, not an already
connected end-to-end release controller or post-promotion rollback monitor.
Dashboard build overrides, promotion of older preview artifacts, deploy hooks
and already-built artifacts can bypass repository build commands; restrict those
paths operationally. Provider settings have not been inspected or changed here.

## Trusted release evidence

A trusted external controller must first test the exact candidate commit on a
separately configured staging/canary service, with isolated test credentials and
an appropriate staging database. Collect migration success and compatibility,
readiness, [smoke checks](deployment-smoke.md), and observed candidate HTTP error
metrics. Stable-origin task 139 results are not proof of a candidate commit:
that workflow does not bind responses to deployment revisions. Independently
verify the candidate's provider deployment identity and commit. Production schema
compatibility needs explicit verification; isolated migration tests alone do not
establish production compatibility.

Construct a report with these fields:

```json
{
  "version": 1,
  "provider": "render",
  "target": "ACTUAL_PROVIDER_SERVICE_ID",
  "environment": "production",
  "commit": "EXACT_40_CHARACTER_LOWERCASE_COMMIT_SHA",
  "issued_at": 2000000000,
  "migration": true,
  "readiness": true,
  "smoke": true,
  "schema_backward_compatible": true,
  "error_rate": {
    "window_start": 1999999700,
    "window_end": 2000000000,
    "requests": 100,
    "server_errors": 0
  }
}
```

This schema example is not usable approval. Timestamps, counts and check results
must come from real candidate observations. `provider` is `render` or `vercel`;
`target` is the specific service/project ID. Count candidate HTTP 5xx responses
consistently, not those from a previous deployment. At least 100 requests, a
5–15 minute observation window ending within 60 seconds before issuance, and at
most 1% server errors are required. Missing metrics, insufficient traffic and
malformed counters block release. Use representative canary traffic; a few health
requests are not an error-rate measurement. Observe longer or run controlled
representative staging traffic when volume is low.

Sign the **exact UTF-8 JSON bytes** with HMAC-SHA256, using a random secret of at
least 32 bytes represented as an environment string. Encode the signature as
lowercase hexadecimal. Configure provider build environment:

- `RELEASE_GATE_KEY`: the signing secret, never committed or logged.
- `RELEASE_EVIDENCE_JSON`: the exact signed JSON, without reserialization.
- `RELEASE_EVIDENCE_HMAC`: its hexadecimal signature.

Only a trusted controller/operator should set these values. A signature proves
key possession, **not the truth of assertions**. This repository does not yet
provision that controller, collect provider metrics or distribute evidence.
Never auto-sign untrusted dispatch payloads or unchecked manual success flags.
Keep credentials out of PR jobs, restrict environment administration and rotate
exposed keys. The shared key also gives trusted provider builds signing authority;
isolate them from untrusted code. No production secrets are added to the repo.

Reports expire after 15 minutes. Commit, provider and target binding prevent
cross-release reuse. The same target/commit can reuse valid evidence until expiry;
there is no single-use nonce store. Failed, stale, tampered, missing, future-dated
or incorrectly typed evidence blocks builds with a sanitized fixed reason.
Freshness is checked at build start, not again after a long build or on later
promotion. A release controller must recheck candidate health/metrics before
promoting an already-built artifact; this gate does not cover that path.

Identity comes from [Vercel system variables](https://vercel.com/docs/environment-variables/system-environment-variables)
`VERCEL_GIT_COMMIT_SHA` / `VERCEL_PROJECT_ID`, or [Render default variables](https://render.com/docs/environment-variables)
`RENDER_GIT_COMMIT` / `RENDER_SERVICE_ID`. Enable Vercel system-variable access;
missing identities fail closed, including CLI builds without Git identity.
There is no fallback SHA input.

## Failure handling and limits

Render's existing `/api/ready` check remains a runtime barrier:
[Render waits for healthy instances before routing](https://render.com/docs/health-checks).
These gates apply only when providers honor the updated repository build commands;
manual setup and dashboard overrides need verification. Existing running apps
are not modified by the gate, and no live provider behavior was tested here.

On failure, preserve the known-good app, investigate the fixed reason, correct
the candidate, rerun checks, issue fresh evidence and retry. Never change failed
flags to true merely to unblock deployment. For post-promotion regressions, use
the provider's reviewed rollback procedure with an explicit known-good deployment,
then verify readiness and smoke checks. Do not automatically undo Supabase
migrations: application rollback requires schema compatibility; destructive down
migrations need separate review and data recovery.

```text
python -m pytest tests/test_release_gate.py tests/test_ci_checks.py
python verify/ci_checks.py
python verify/release_gate.py --provider render
```

The last command fails without evidence. Tests use synthetic keys and reports,
not production deployments or migrations. Existing security findings are not
waived; the controller must separately enforce required CI/security approvals.
