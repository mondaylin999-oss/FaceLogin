# FaceLogin architecture

FaceLogin is a Flask application with password, WebAuthn passkey, and optional
face authentication. `app.py` exposes the application factory; `wsgi.py` is the
production WSGI entry point. `app_factory/` assembles configuration, Flask
extensions, blueprints, request hooks, and runtime dependencies.

## Backend boundaries

- **HTTP boundary:** `routes/` receives requests, validates input, and returns
  responses. It includes password, passkey, face, dashboard, and session routes.
- **Service boundary:** `services/` owns authentication, session lifecycle,
  passkey verification, face enrollment and matching, audit events, and health
  checks. Routes are HTTP adapters; services own the workflows.
- **Infrastructure boundary:** `app_factory/`, `config.py`, `extensions.py`,
  `models/`, and deployment configuration bind the application to Flask,
  PostgreSQL, local storage, and the optional InsightFace model.

Services do not import routes. The application factory is responsible for
wiring runtime dependencies, including test substitutes. These boundaries keep
HTTP handling separate from domain behavior and infrastructure concerns.

## Data and authentication

Authentication uses `users`, `passkey_credentials`, `face_data`, `login_logs`,
`session_records`, and `security_events`. School records use separate `students`,
`teachers`, `school_classes`, `class_enrollments`, `scheduled_lessons`, and
`attendance_records` tables. SQLAlchemy models are in `models/`; the current
standalone schema is `database/schema.sql`, while Supabase changes are versioned
in `supabase/migrations/`. See [school records](school-records.md) for the
attendance constraints and rollout boundary.

Passwords are hashed. Passkeys store public credentials, not private keys.
Face enrollment stores embeddings, with face images optional and disabled by
default. Session records support rotation, idle and absolute timeouts, and
revocation. Login logs and security events provide audit history.

Face matching uses `services/face_index.py` as an in-process index over
database-backed embeddings. Liveness challenges also hold process-local
state. For multiple workers, see the session-affinity and rate-limit notes in
`deploy/README.md`.

## Deployment and verification

`render.yaml` and `vercel.json` configure the two supported hosting targets.
Both require a production secret and PostgreSQL connection configured outside
Git. The optional InsightFace model is not committed; see
`insightface_model/README.md` and `verify/download_model.py`.

`/api/health` checks application and dependency readiness. Tests run with
`python -m pytest` and do not need a live database or camera. See
`verify/README.md` for environment, HTTP, and manual camera checks.
