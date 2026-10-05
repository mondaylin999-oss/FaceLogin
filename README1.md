# FaceLogin — developer and operator guide

For the people using the site, see the [user guide](README.md). This document
explains the current code and the work still required before a school can use
face check-in with real students.

## What ships

FaceLogin is a Flask application backed by PostgreSQL. It supports password,
WebAuthn passkey, and optional face sign-in; account-scoped login history and
session revocation; privacy controls; and optional school records with
teacher-reviewed attendance. The browser uses vanilla JavaScript and camera
APIs. Face analysis uses InsightFace/OpenCV/ONNX Runtime when installed.

School records are separate from authentication records: students, teachers,
classes, enrollments, scheduled lessons, one attendance record per student per
lesson, face-verification history, attendance windows, and correction history.
The school flow uses claimed-identity **1:1** face verification, not a
whole-school **1:N** search. The ordinary FaceLogin sign-in still identifies
among enrolled accounts. Neither path is an assurance of continuous physical
presence in class.

## Local development

Use Python 3.11 or 3.12 and PostgreSQL. On Windows PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r requirements-face.txt
Copy-Item .env.example .env
```

Set a new `SECRET_KEY` and a working `DATABASE_URL` in `.env`. For a new,
standalone PostgreSQL database, apply [database/schema.sql](database/schema.sql).
For an existing standalone database, review and apply
[database/migrate_existing.sql](database/migrate_existing.sql). Then run
`python app.py` and open `http://127.0.0.1:5000`. `app.py` is a development
server; use [deployment guidance](deploy/README.md) for production hosting.

The face dependencies are separated so the app can still provide password and
passkey sign-in if face inference cannot be installed. Download the selected
model pack before face testing, for example:

```powershell
python verify/download_model.py buffalo_sc
python verify/verify_setup.py
```

The model pack is not committed. Read the
[model licence and pack notes](insightface_model/README.md) before any school
or commercial use. Model changes require a new threshold evaluation.

## Code map

| Location | Responsibility |
| --- | --- |
| `app.py`, `app_factory/`, `wsgi.py` | Application factory, runtime configuration, production entry point |
| `routes/`, `templates/`, `static/` | HTTP routes and browser UI |
| `services/` | Authentication, face matching, school policy/attendance, sessions, retention, health |
| `models/`, `extensions.py` | SQLAlchemy models and Flask extensions |
| `database/`, `supabase/migrations/` | Standalone SQL and versioned Supabase migrations |
| `verify/`, `tests/` | Local checks, pilot reporter, and automated tests |
| `render.yaml`, `vercel.json`, `deploy/` | Hosting definitions and operations guides |

See the [architecture overview](docs/architecture.md) for the service
boundaries and the [school records guide](docs/school-records.md) for schema,
role checks, and attendance states.

## School rollout is fail-closed

Do **not** enable school flags on an unmigrated database. In Supabase, apply
the versioned files in `supabase/migrations/` in filename order, including
school records, staff face verification, attendance windows, review, and
student biometric safeguards. A GitHub push does not apply migrations to a
live Supabase project. Keep a backup and verify compatibility first.

`SCHOOL_SAFEGUARDS_ENABLED` gates school routes using the student preference
columns. `SCHOOL_ATTENDANCE_ENABLED`, `SCHOOL_ATTENDANCE_REVIEW_ENABLED`, and
`SCHOOL_MANUAL_ATTENDANCE_ENABLED` are required for the supervised manual
route. Biometric verification/check-in has further requirements:

- `SCHOOL_ENROLLMENT_ENABLED` and `SCHOOL_BIOMETRIC_APPROVED`;
- nonempty approval, privacy-assessment, pilot-report, and jurisdiction
  references;
- a 1–3650 day `SCHOOL_BIOMETRIC_RETENTION_DAYS` value;
- `SCHOOL_PILOT_APPROVED=true` and an unexpired ISO
  `SCHOOL_PILOT_REVIEW_BY` date;
- the manual and teacher-review routes enabled, plus liveness checks for an
  individual scan.

All these settings default to off or blank. They are **operator attestations,
not evidence of legal compliance or a successful pilot**. The school must
approve its own privacy assessment, child/parent permission process,
non-biometric alternative, restricted staff access, and records policy for its
jurisdiction. Do not test real students before that approval. The current
head-turn challenge is not dedicated presentation-attack detection; prepared
video, masks, and camera-feed attacks remain concerns.

Teacher-opened windows last at most 15 minutes and cannot be reopened for a
lesson. Biometric or teacher-supervised manual check-in creates a provisional
`needs_review` attendance row. After a lesson ends, the assigned teacher can
record a final status and reason; corrections are audited. The manual route
does not require a face profile or biometric approval. A student can opt out;
that blocks school face matching and deletes the linked account's face samples,
also disabling optional personal face sign-in. See
[docs/school-records.md](docs/school-records.md) for the full behavior and
limitations.

Use the local, aggregate-only [pilot reporter](verify/school_pilot.py) to
summarize labeled genuine, impostor, photo, and video attempts by camera,
lighting, and broad age group. It does not perform testing or approve a pilot.
Keep pilot images, identities, and raw records out of Git. Measure both false
matches and false rejects with the actual school equipment.

Face-sample retention and school-record retention are different. The
`flask purge-school-face-data` command is a dry run unless given `--apply`;
schedule it only after reviewing the school's policy. It does not delete
attendance, correction, or verification metadata. The school must define and
implement those records' separate retention/deletion schedule. See
[privacy controls](docs/privacy-controls.md) for personal face-data settings.

## Verification

Install `requirements-dev.txt` for local tests and `requirements-ci.txt` for
the CI quality/security tools. Useful commands:

```powershell
python -m pytest -q
python -m pytest --browser-e2e tests/test_browser_e2e.py -q
python -m black --check .
python -m ruff check .
python verify/ci_checks.py
```

Browser tests use a simulated camera. PostgreSQL integration/migration tests
require an isolated `TEST_POSTGRES_URL`; see
[docs/postgres-tests.md](docs/postgres-tests.md). Synthetic fixtures, a green
test suite, and a dry-run pilot report do **not** establish real-camera
accuracy, spoof resistance, live provider behavior, or school approval.

Known strict expected failures remain documented for
[concurrent face enrollment](docs/concurrent-enrollment.md),
[concurrent liveness finalization](docs/liveness-deterministic-tests.md), and
[malformed authentication inputs](docs/auth-property-tests.md). Resolve them
before treating a school face deployment as ready. Review current dependency
advisories and the limits of CI in [docs/ci-pipeline.md](docs/ci-pipeline.md).

## Hosting and releases

`render.yaml` defines a Render web service with `/api/ready` as its health
check. `vercel.json` defines a Flask build on Vercel. Both require production
secrets and a migrated PostgreSQL/Supabase database configured **outside** Git.
Neither file proves that a live provider is configured or healthy. Camera
access requires HTTPS except on localhost.

Both provider build commands start with `verify/release_gate.py`. They fail
closed without fresh, signed evidence for the exact provider, target, and
commit. A trusted controller to collect real staging metrics and issue that
evidence is **not** provisioned in this repository. See the
[release-gate runbook](docs/release-gate.md) before assuming a push will
deploy; never set approval fields to true merely to make a build pass.
Live [smoke checks](docs/deployment-smoke.md) and provider settings require
separate configuration. A code rollback does not undo a Supabase migration.

The liveness challenge store and default rate-limit store are process-local.
Multiple workers need deliberate session affinity/shared state and shared
rate limiting; see [deployment guidance](deploy/README.md). Review backups,
restore behavior, deletion requests, access, alerts, and the
[incident runbook](deploy/RUNBOOK.md) before real student data is introduced.
