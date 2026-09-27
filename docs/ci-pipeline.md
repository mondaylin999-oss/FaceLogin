# Pull-request checks (task 135)

[Task 140's release gate](release-gate.md) blocks provider builds without recent,
signed, commit-bound check evidence. This requires external controller setup;
it is separate from CI branch protection and post-deployment smoke events.

Every pull request, push to main, and manual dispatch runs these workflows with
read-only repository permissions, pinned action commits, timeouts, and no
production secrets. There are no path filters or continue-on-error bypasses.

| Workflow/job | Checks |
| --- | --- |
| Pull request checks / quality | Black, Ruff, mypy, deployment manifests, SQLite suite and 99% service coverage |
| Pull request checks / security | Bandit; Python vulnerability, license and outdated-package checks |
| Pull request checks / browser-dependencies | npm vulnerability, lockfile license and outdated-package checks |
| PostgreSQL integration tests | PostgreSQL 16/18; real SQL schema/migration validation followed by integration and concurrency tests |
| Browser end-to-end tests | Real Chromium journeys and axe accessibility scans |

Black checks all project Python; Ruff enforces E4/E7/E9/F correctness and import
rules. [Formatting and linting](code-quality.md) documents scope and commands. Mypy
checks the [11-module gradual boundary](static-types.md), requiring typed functions
and generic arguments, and cross-checking calls between selected modules. Legacy
imports remain skipped; missing imports are not globally suppressed. This is
project-wide formatting/linting, but **not full-repository type safety**.
Tool versions are pinned in requirements-ci.txt; transitive
Python/runtime dependencies are not fully locked.

Bandit gates medium/high severity with medium/high confidence, across application
packages, entry points, and verification scripts (not synthetic test fixtures).
Low-severity/confidence findings are outside this gate. pip-audit fails on known
vulnerabilities or audit failures, with no ignored advisory IDs. It audits the
resolved environment, including tools and Linux face dependencies in CI, not
only direct manifest pins. No automatic dependency upgrades are performed.

[Dependency policy](dependency-policy.md) adds fail-closed metadata/license
review and outdated reports; unknown licenses require review, not silent approval.

## Local commands

```text
python -m pip install -r requirements-dev.txt -r requirements-ci.txt
python -m black --check .
python -m ruff check .
python -m mypy
python verify/ci_checks.py
python -m pytest --cov=services --cov-fail-under=99 --tb=short -rxX
python -m bandit -r app_factory models routes services utils verify app.py config.py extensions.py serve.py startup_errors.py wsgi.py -ll -ii
python -m pip_audit --local --progress-spinner off
```

The [PostgreSQL harness](postgres-tests.md) requires a disposable loopback
TEST_POSTGRES_URL. Run `python -m pytest --postgres tests/test_migrations.py`.
Tests execute the actual schema SQL and legacy upgrade twice in isolated
generated schemas, check ORM column presence and critical constraints/indexes,
and verify that synthetic account, embedding, and history records survive.
They do not contact Supabase or apply a migration to production. An invalid
GROUP BY in the legacy duplicate-username query was found and fixed.

Deployment checks validate entry points, required build inputs, secret placeholders,
secure cookies, and Render readiness configuration. Existing health and startup
tests exercise the application. This is **not** a live Vercel/Render build or
deployment smoke test; [task 139](deployment-smoke.md) adds a separate
completion-triggered workflow requiring configured origins and a Render trigger.
CI does not deploy,
download production account data, or change provider settings.

## Findings and merge policy

Local quality, deployment, and real PostgreSQL 18 migration checks pass. Security
does not: Bandit reports the public-server bind, HIBP SHA-1 lookup, and two urllib
calls for review. These findings are not all necessarily exploitable, but are
not suppressed. Local pip-audit returned 49 advisory rows across nine installed
packages (including duplicate rows and developer tooling); this is not 49 unique
production vulnerabilities. Core pins such as Flask, Werkzeug, Jinja2, and
Waitress have findings. The new security job is therefore expected to fail until
review/remediation; a working pipeline is not a clean security bill of health.

Existing strict xfails remain visible (three malformed-input cases, liveness
concurrency, and seven PostgreSQL enrollment races); they are not fixes. Browser
manual-review accessibility items also remain. Windows local results do not prove
the remote Linux jobs passed, and PostgreSQL 16 is validated by CI, not locally.

GitHub branch protection/rulesets must make these job names required before the
pipeline can block merges. This task does not change repository rules or disable
existing provider auto-deploy; a direct main push can still deploy despite a red
security job. Review dependency findings before treating main as deployment-ready.
