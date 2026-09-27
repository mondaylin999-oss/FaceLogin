# Synthetic production checks (task 122)

The GitHub Actions workflow `Synthetic production checks` runs every 15 minutes
or via manual dispatch. It is skipped until repository variable
`SYNTHETIC_TARGETS_JSON` is configured. Supply trusted production origins, e.g.:

```json
[{"name":"render","url":"https://your-render-host.example"},
 {"name":"vercel","url":"https://your-vercel-host.example"}]
```

Use actual public HTTPS origins, not example addresses. URL credentials, paths,
query strings, fragments, nonstandard ports and private/reserved DNS addresses
are rejected. Targets come from operator configuration, not request data. No
deployment URL is guessed or probed by repository implementation/testing.
Redirects are not followed, so use the final canonical public hostname. TLS
verification is enabled. The checkout action is pinned to a verified v4 commit;
workflow permissions are read-only and repository credentials are not persisted.

Checks cover login/password/passkey UI, privacy page, liveness, readiness (which
verifies the database schema and required dependencies), CSRF rejection without
a token, unauthenticated protected-endpoint denial, valid-CSRF passkey options,
and the face-login page. An intentional incident-safe-mode face page is accepted
only with its explicit disabled message and no camera script. Readiness must
still pass. Login and logout completion, account creation, face enrollment,
database writes and biometric processing are not invoked.

Each run uses its own anonymous cookie jar. The passkey-options POST only creates
an expiring anonymous browser challenge; no credential is signed or submitted.
CSRF rejection is tested against this same non-destructive endpoint, not the
password-login endpoint, avoiding lockouts/audit rows if CSRF is misconfigured.
Ordinary request logs, limiter counters and anonymous session cookies are expected
side effects. No users, audit/security rows or biometric records should be added.
The runner does not possess passwords, authenticated session cookies or WebAuthn
credentials. It never outputs response bodies, headers, cookies, CSRF/challenge
values or raw exceptions, only fixed check names, booleans and elapsed time.

Local invocation: `python verify/synthetic_production.py --url https://your-host`.
Alternatively set `SYNTHETIC_BASE_URL`. No third-party Python package is required.
Exit 0 means all checks passed; 1 means a check failed; 2 means invalid target or
runner configuration. Requests use a 10-second socket timeout and bounded response
bodies. The workflow imposes a five-minute overall job deadline. These are not
inference smoke tests or full authenticated end-to-end checks. They do not satisfy
the controlled-authentication-success SLO from task 119.

The schedule is committed but production targets are not configured by this task.
GitHub scheduled runs may be delayed or disabled by repository/platform policies;
do not treat this cadence as the one-minute availability collector specified in
SLOS.md. Check run-history freshness separately. Connect failed workflow results
to your monitoring/paging service if required; no notification subscription or
Codex recurring automation is installed here. Configure rate limits and target
availability so the scheduled public checks are permitted; do not disable CSRF
or authentication protections to make them pass.
