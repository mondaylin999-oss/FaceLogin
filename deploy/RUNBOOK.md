# FaceLogin operational incident runbook

Task 123 covers model failure, database outage, secret exposure, biometric
incidents, failed deployments and rollback. This is a response guide, not an
automatic recovery job. Assign an incident commander, technical responder and
communications/security owner before production changes. Only authorized
operators change deployment configuration, credentials, data or traffic routing.

## First response and evidence

1. Record UTC start time, affected environments/regions, symptoms, deployment
   identifier and last known healthy commit. Open an access-controlled incident
   record. Assign owners and an update cadence based on impact.
2. Confirm scope using `/api/live`, `/api/ready`, hosting status and synthetic
   run history. Alive is not ready; a missing probe is not a successful probe.
   Authentication can be unavailable even while the process answers.
3. Review fixed startup codes, request IDs and aggregate metrics. Use
   `/diagnostics` only with an allowlisted operator session when authentication
   and the database still work. Do not bypass authentication to reach diagnostics.
4. Preserve relevant deployment IDs and redacted logs with restricted access.
   Do not paste passwords, URLs containing credentials, cookies, authorization
   headers, images, embeddings, user lists or raw database dumps into tickets.
   Evidence handling, retention and deletion need an approved owner.
5. Pause unrelated releases. Choose the narrowest effective containment. Record
   changes, approval, operator and UTC time. Do not weaken CSRF, rate limits,
   TLS, passkey verification or session validation to make a check pass.

| Symptom | Initial response | Recovery evidence |
| --- | --- | --- |
| Model unavailable | Enable incident-safe mode if password/passkey fallback is acceptable | Core readiness, then loaded model and controlled face verification |
| Database unavailable/pool exhausted | Stop risky writes/retries; inspect database and connection capacity | Schema/readiness and controlled authentication |
| Secret exposure | Restrict exposed access and rotate affected credentials | All instances on new secrets; old credentials rejected |
| Biometric incident | Restrict all affected biometric routes, not just login | Containment review, integrity checks and approved restoration |
| New deployment fails | Stop promotion and compare with last healthy release | Compatible rollback/correction passes readiness and checks |

See [HEALTH.md](HEALTH.md), [DIAGNOSTICS.md](DIAGNOSTICS.md),
[STARTUP.md](STARTUP.md), [ALERTS.md](ALERTS.md), [SLOS.md](SLOS.md) and
[SYNTHETIC-CHECKS.md](SYNTHETIC-CHECKS.md) for measurement contracts and gaps.
No alert delivery service is assumed to be configured.

## Model failure

1. Look for `startup.model`, `startup.dependency`, `startup.filesystem`,
   `application.startup_degraded`, an unloaded engine gauge, or increasing
   `facelogin_face_engine_failures_total`. Distinguish engine failures from
   rejected image quality, failed liveness steps and uncertain matches.
2. If core login must remain available, set `INCIDENT_SAFE_MODE=true` and
   restart/redeploy every affected instance. Verify disabled face APIs return
   `face_login_disabled`, password/passkey controls remain present, and readiness
   still passes. Confirm old instances are drained before declaring containment.
3. Inspect model pack presence, actual loaded state, compatible Python/native
   dependencies, provider settings, memory and filesystem access privately.
   A model directory or nonempty ONNX file alone does not prove runtime validity.
   Do not trigger downloads or repeated heavy inference from a health probe.
4. Correct the package/configuration/artifact in a controlled environment and
   test before deploying. Do not loosen identity thresholds or liveness checks
   as an outage workaround.
5. Restore the flag to false only after the corrected engine loads and approved
   controlled face checks pass. Redeploy all instances and confirm normal
   readiness/metrics. Basic synthetic checks do not validate inference.

Incident-safe mode does not disable enrollment or delete face data. For a full
biometric-processing stop, use the containment procedure below. See
[INCIDENT-SAFE-MODE.md](INCIDENT-SAFE-MODE.md).

## Database outage or exhaustion

1. Distinguish schema/permission faults, connectivity, pool checkout timeouts,
   server connection capacity and slow transactions. `startup.database` and a
   failed readiness probe are symptoms; the pool-timeout counter is not a count
   of every database failure.
2. Check the database service and authorized hosting/network settings. Inspect
   connection limits, worker counts, pool sizing, transaction duration and
   deployment overlap. Avoid restart/retry storms that create more connections.
3. Keep destructive maintenance and unrelated writes paused. Apply bounded,
   approved connection/time-out corrections; do not raise limits blindly or kill
   unknown transactions without identifying owners and impact.
4. If diagnosis needs a console, use a trusted environment with deployment
   secrets supplied privately. `flask --app app db-check` performs connectivity
   and aggregate-table checks; keep its output private. The managed server's
   schema preflight may prevent it from binding, but CLI app construction does
   not require that preflight to succeed.
5. For a missing table/column, compare the approved migration history and schema
   with [repository migrations](../supabase/migrations/). A missing ledger is
   unknown, not proof of an unapplied migration. Have the database owner approve
   any migration or restore after a verified backup and compatibility review.
6. Verify `/api/ready`, connection recovery, controlled login/session validation,
   and decreasing failures. Reintroduce traffic gradually and watch capacity.

Never use `init-db --drop`, mass deletion, forced schema downgrade or a blind
database restore as an outage fix. Incident-safe mode cannot repair an unavailable
database; password and passkey access still depend on it.

## Secret exposure

1. Assign a security owner and identify affected credential types and exposure
   scope without copying their values. Restrict access to exposed artifacts while
   preserving approved evidence. Contain active abuse at the appropriate layer.
2. Rotate affected database, application-signing, monitoring and hosting tokens
   through their authorized control planes. Generate new values privately; never
   put them in source, command arguments, logs or incident notes. Review the
   permissions granted by each compromised credential.
3. For `SECRET_KEY`, replace it across every instance and restart/redeploy so
   previously signed browser/session/CSRF tokens are no longer accepted. Do not
   keep the compromised key as a compatibility fallback. This rotation does not
   itself revoke database session rows; have an authorized owner assess and
   explicitly approve additional session revocation/account protection.
4. Verify old credentials are rejected through the owner's safe validation
   procedure, new connectivity works, and fresh password/passkey sessions remain
   valid. Do not test leaked credentials by pasting them into shared tools.
5. Rotate before deciding whether repository history/artifacts need cleanup.
   Deleting a deployment or commit does not invalidate a credential. History
   rewriting, artifact deletion and bulk revocation require separate approval.
6. Review retained artifacts/backups, scope and root cause with the security
   owner. Rolling back code must not restore compromised secrets.

## Biometric incident

1. Assign security and privacy owners. Restrict access to suspected images,
   embeddings, backups and artifacts; preserve only approved evidence. Treat
   embeddings as sensitive data, not harmless identifiers.
2. Enable incident-safe mode as immediate face-login containment. If enrollment,
   storage or biometric access is implicated, block all affected biometric routes
   at the routing/hosting layer, or stop the affected application. The flag alone
   is not complete biometric containment. Preserve safe core login only if its
   integrity and access boundaries are trusted.
3. Review incident scope, unauthorized access, retention/image storage and
   credential compromise privately. Do not export real face data into debugging
   notebooks, support tickets, synthetic checks or test fixtures.
4. Have owners determine account notifications, communications, evidence retention
   and further obligations through the organization's approved process. This
   runbook does not invent a notification deadline or authorize deletion.
5. Obtain explicit approval before biometric deletion, re-enrollment or restore.
   The application's deletion/index-invalidation path is preferable to ad hoc
   row edits, but image deletion can be best-effort; verify actual storage too.
   Check authorized replicas, derived indexes, retention artifacts and backups.
   Do not silently resurrect deleted profiles from a backup.
6. Repair the cause, confirm consent/access and deletion outcomes where relevant,
   and validate with synthetic/non-identifying test data in a controlled setting.
   Restart affected workers to remove stale in-memory state when required.
   Restore biometric routes only after security/privacy approval.

## Failed deployment

1. Stop promotion or further releases and capture release/commit ID, startup
   category, readiness state and deploy time. Compare with the last healthy
   release. Keep request IDs and sanitized events, not credential-bearing logs.
2. Check configuration, dependency build, packaged models, migration status and
   server startup command. Render uses `python serve.py`; imported WSGI/serverless
   hosts have different lifecycle ownership. Avoid changing secrets or schema
   simply to reproduce a deployment failure.
3. Run the credential-free synthetic checks only against the intended canonical
   HTTPS target. A passing public-page probe does not prove login/inference or
   schema compatibility. Inspect coverage and configuration before interpreting
   an unknown alert as recovery.
4. Choose an approved forward correction or rollback based on schema/configuration
   compatibility and security fixes. Do not promote an artifact whose runtime
   schema requirements cannot be met. Use the rollback procedure below.

## Rollback

1. Select and record a verified last healthy artifact/commit and an operator with
   deployment authority. Review changes since it, including migrations, session
   handling, credential changes and security patches. An older build may be unsafe.
2. Confirm that the candidate can run against the **current** database schema and
   current, rotated credentials. Application rollback does not reverse migrations,
   provider settings or database contents. Do not undo secret rotation.
3. If compatible, promote/redeploy the approved artifact through the host's
   supported release mechanism. If repository rollback is required, prepare an
   approved revert commit using normal Git history; do not force-push or reset
   main. Merge-commit reverts need an explicit mainline/impact review.
4. If schema compatibility is uncertain, keep traffic contained and ask the
   database owner for a tested forward fix or restore plan. Any data restore must
   have explicit approval, verified backup, recovery-point expectations, and a
   review of post-backup writes, deletion/consent changes and irreversible loss.
5. Allow graceful draining on managed Waitress instances, within the configured
   hosting termination budget. See [SHUTDOWN.md](SHUTDOWN.md). Forced termination
   does not guarantee completion or cleanup; record its impact if unavoidable.
6. Verify every target and active instance: readiness, generic public health,
   synthetic checks, controlled password/passkey access, session validation,
   model state when required, and representative compatible database operations.
   Make no claim that the simple synthetic runner checks full authentication.
7. Observe recovery for at least five continuously healthy minutes with fresh
   trustworthy monitoring data. Keep broader observation for the incident's
   traffic/risk profile. Unknown/missing monitoring must not close the incident.

## Closure and follow-up

Record approved containment/remediation, release identifiers, timestamps,
verification results, data-loss/deletion implications and unresolved risks.
Obtain the responsible owner's approval to restore traffic and remove time-bound
alert silences. Confirm no old configuration/compromised instance remains.
Create a blameless follow-up covering cause, detection gaps, durable corrective
actions and owners. Review error-budget impact without retroactively excluding
the incident. Store the report under the organization's restricted-access policy.
