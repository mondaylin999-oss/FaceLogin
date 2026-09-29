# Service-layer regression coverage

[Liveness progress tests](liveness-progress.md) cover semantic steps, countdown,
timeout with a stalled request, late responses and disabled-liveness wording.

[Enrollment guidance tests](enrollment-guidance.md) check local advisory metrics,
fallback behavior and the absence of automatic sample uploads.

[Security dashboard tests](security-dashboard.md) cover account isolation,
minimized metadata, bounded activity, methods and recommended-action states.

[Empty/error-state tests](empty-error-states.md) cover user recovery guidance,
with separate opt-in browser checks for camera and service failures.

[Deployment smoke checks](deployment-smoke.md) provide separate GET-only
post-deployment checks; local tests do not contact hosting providers.

Task 126 adds direct service tests for password authentication, identity and
enrollment, liveness, face-index lookup, login history, passkeys, and sessions.
Run from the repository root after installing `requirements-dev.txt` into the
project's virtual environment:

```bash
python -m pytest
python -m pytest --cov=services --cov-branch --cov-report=term-missing
```

The second command uses `.coveragerc` to report the seven named service modules
and fail below 99% **combined statement and branch coverage**. This is not a
whole-application coverage claim or a per-module threshold. Ordinary pytest
remains usable without the optional coverage plugin. Coverage output is ignored
by Git. The development requirements already include pytest-cov.

## What the tests exercise

| Area | Contracts |
| --- | --- |
| Password authentication | Registration races/errors and rollback, audit outcomes, blank lookup, lockout suppression/backoff/cap/reset, password reuse/confirmation, failed password-change persistence, redirects with and without request context |
| Identity | Staging limits/corruption, image-storage compensation after failed commit, cancel/delete/activation rollback, missing owners, best-distance verification, duplicate-owner filtering, retention and best-effort versus strict image cleanup |
| Face index | Empty/zero probes, changed dimensions, corrupt/zero/staged rows, cache warm/invalidate, top-k bounds, singleton lock recheck |
| Liveness | Exact pose boundaries, unknown actions, deterministic sequence, public-state privacy, capacity eviction, expiry including purge/get boundary, discard/clear |
| Login history | Invalid methods, failed and deferred commits, anonymous events, bounded details, ownership, ordering, pagination bounds, successful/failed method/date statistics |
| Passkeys | Missing dependencies, stable user handle, credential exclusions, verification policy arguments, safe verifier errors, duplicate/constraint rollback, malformed/unknown IDs, disabled accounts, counter and metadata updates |
| Sessions | Coarse device/network metadata, UTC normalization, positive timeout floors, rotation, missing/unknown/cross-owner cookies, idempotent/current/bulk revocation, activity-write boundary |

These tests complement existing route/security tests; run the **entire suite**
for the coverage gate, not just the new files. Error injection at the commit
boundary keeps actual SQLAlchemy rollback behavior in the core-service tests.
Synthetic embeddings, images, public-key placeholders and private temporary
folders are used; no production database, real biometric samples, live accounts,
webcam, model download, or production credentials are accessed.

## Limits and interpretation

All reported statements in the seven modules are exercised. One branch remains:
`ChallengeStore._purge_locked` defensively checks whether a popped expired entry
exists. Its absent-entry arm cannot be reached through the supported store API:
the expired keys are collected and removed under the same lock. It is left
visible in the report, not hidden with a new coverage exclusion or fabricated
dictionary behavior. Existing source-level `pragma: no cover` annotations still
apply, including optional-dependency import fallbacks. Additional tests exercise
best-effort filesystem errors and dummy-hash failure even where existing code
excludes those lines.

Passkey cryptographic verifiers are stubbed only in direct service tests; these
prove service decisions and persistence, not signature validation or a real
authenticator ceremony. In-memory SQLite does not prove PostgreSQL behavior or
concurrent enrollment safety. [PostgreSQL integration](postgres-tests.md) provides
separate real-server checks. [Concurrency tests](concurrent-enrollment.md) expose
seven unresolved enrollment races as strict known failures, not passing safety checks.
Native model correctness, real-camera liveness,
browser end-to-end tests, and production readiness remain separate checks.
Coverage alone is not evidence that those systems work.

[Authentication property tests](auth-property-tests.md) add bounded generated
inputs and document three unresolved malformed-input failures as strict xfails.

[Image fuzz tests](image-fuzz-tests.md) cover bounded synthetic corruptions,
channel normalization, byte limits, and both face image endpoints.

[Deterministic liveness tests](liveness-deterministic-tests.md) inject clock and
random ordering, cover replay/expiry, and expose a concurrent final-step race.

[Face-threshold regressions](face-threshold-regression.md) use stored anonymous
synthetic embeddings to pin matching, ambiguity, and verification boundaries.

[Browser end-to-end tests](browser-e2e-tests.md) exercise real Chromium UI and
backend flows with a simulated camera; opt in with `--browser-e2e`.

[Accessibility automation](accessibility-tests.md) adds strict local axe scans of
authentication, dashboard, profile, history, privacy and error pages in both themes.

[Pull-request checks](ci-pipeline.md) combine quality, security, SQL migration,
deployment input, PostgreSQL, and browser gates with explicit scope and limitations.

[Static contracts](static-types.md) validate the expanded 11-module mypy boundary
with positive and negative parse-only fixtures.

[Quality gates](code-quality.md) verify pinned Black/Ruff reject bad layout and
code errors without modifying inputs.

[Dependency checks](dependency-policy.md) use offline fixtures for license,
vulnerability, outdated and scanner-failure decisions; live scans remain separate.

[Camera permission recovery](camera-permissions.md) documents safe browser hints,
simulated error states, preflight checks and cleanup after a late permission grant.

[Privacy controls](privacy-controls.md) cover explicit face-storage consent,
account-only metadata export, retention disclosure and their test limits.

[Standard forms](standard-forms.md) cover shared validation, required cues,
keyboard focus, action placement and the server-side fallback.

[Accessibility audit](accessibility-audit.md) covers landmarks, focus recovery,
inline confirmations, reduced motion, contrast and remaining manual checks.

[Loading states](loading-states.md) cover form submission, history pagination,
camera preparation and model-check progress with opt-in browser checks.

[English–Myanmar support](i18n.md) covers the language selector, local catalog,
safe backend and browser text translation, privacy wording and locale-aware dates.
