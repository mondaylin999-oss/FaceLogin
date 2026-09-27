# Post-deployment smoke checks (task 139)

[Release gate](release-gate.md) adds a separate fail-closed build barrier. Smoke
events alone do not authorize production builds or perform rollback.

The `Deployment smoke tests` workflow checks configured public origins after a
successful GitHub deployment event, an authorized `deployment-ready` repository
dispatch, or a manual workflow run. It does not deploy or roll back the app.

## Setup

Set the repository Actions variable `SMOKE_TARGETS_JSON` to a JSON array containing
your actual origins, for example:

```json
[{"name":"vercel","url":"https://YOUR-VERCEL-ORIGIN"},{"name":"render","url":"https://YOUR-RENDER-ORIGIN"}]
```

Replace both placeholders. Without this variable the job is skipped, not a
successful production verification. Only public HTTPS origins are accepted;
credentials, nonstandard ports, paths, query strings, and fragments are rejected.

[Vercel's GitHub integration](https://vercel.com/docs/git/vercel-for-github)
emits deployment status events unless that integration setting is disabled.
For Render, a trusted completion bridge must validate a successful `deploy_ended`
webhook and send GitHub `repository_dispatch` with event type `deployment-ready`.
[Render webhooks](https://render.com/docs/webhooks) require Pro or higher; the
checked-in free plan therefore needs a manual run or an independently configured
authorized completion integration. A Render deploy hook starts a deployment and
is not a completion notification. This change does not provision a bridge,
change provider plans, or configure repository variables.

Every successful deployment event checks all configured stable origins, including
when the event concerns a preview. Event URLs, revisions, and dispatch payloads
are not executed or used as targets: checkout always uses trusted `main`. Thus
these checks verify the currently served origins, not the exact event's commit.

## Checks and limitations

Four GET requests verify liveness, readiness/database access, the password login
form, and the face page. A fifth check verifies HTML security headers, including
CSP, HSTS and no-store. Readiness checks database connectivity, required tables,
columns and SELECT rights through the server's LIMIT 0 probes; no user rows or
credentials are returned. The documented incident fallback is accepted only as
an explicit `face_mode: disabled`, not normal face availability.

No login, face upload, POST, authenticated account or database mutation is used.
Logs contain fixed check names, pass/fail, latency and face mode, never response
bodies, cookies, tokens or exception text. Redirects are rejected, response reads
are bounded, and each request has a ten-second timeout. Public DNS validation is
preflight validation, not DNS pinning; use trusted repository-configured targets.

Run locally from the repository root:

```text
python -m verify.deployment_smoke --url https://YOUR-ACTUAL-ORIGIN
```

Exit codes are 0 for passed checks, 1 for failed checks and 2 for configuration
failure. A transient failure remains a failure; rerun after investigating it.
These probes do not prove passkey ceremonies, camera recognition, model accuracy,
full database privileges, or authenticated workflows. Required branch checks and
deployment promotion gates remain separate setup. No live provider deployment
was verified while implementing this workflow.
