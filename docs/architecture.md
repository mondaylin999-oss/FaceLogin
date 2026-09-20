# FaceLogin 3.0 Architecture

This document describes the repository as it exists today and then proposes an incremental target architecture that preserves current runtime behavior while making the system easier to reason about, scale, and evolve.

## 1. Scope

FaceLogin is a Flask web application for passwordless face sign-in with a password fallback. The app combines:

- a Flask app factory in `app.py`
- three primary blueprints in `routes/`
- domain services in `services/`
- SQLAlchemy models in `models/`
- a browser-side camera flow in `static/js/`
- a PostgreSQL-backed relational store with a custom in-memory face index
- InsightFace-based face detection and embedding generation

The repository is intentionally structured as a single-process web app, not yet a distributed system. That is an important constraint for the target architecture: the design should add modularity and operability without forcing a behavior change.

---

## 2. Current architecture

### 2.1 Runtime entry points

The application is created by the factory in `app.py`:

- `create_app()` chooses configuration using `config.py`
- it loads environment-driven settings and validates the secret key
- it initializes Flask extensions (`db`, `migrate`, `login_manager`, `csrf`, `limiter`)
- it imports the SQLAlchemy metadata and user model
- it registers the `auth`, `face`, and `dashboard` blueprints
- it wires request hooks, security headers, and CLI commands
- it optionally preloads the face model based on `FACE_EAGER_LOAD`

`wsgi.py` then exposes the production app object for a WSGI server. The app is designed to run behind a reverse proxy, with `ProxyFix` enabled when configured.

### 2.2 Application factory and extension wiring

The configuration layer in `config.py` is environment-driven. It supports:

- `development`
- `production`
- `testing`

A single `BaseConfig` defines paths, session settings, security settings, database connection settings, rate limits, threshold tuning, liveness settings, and InsightFace parameters.

The extension singletons live in `extensions.py`:

- `db` = Flask-SQLAlchemy
- `migrate` = Flask-Migrate
- `login_manager` = Flask-Login
- `csrf` = CSRFProtect
- `limiter` = Flask-Limiter

This pattern keeps model and service modules independent of the app instance while allowing the app factory to attach the actual Flask runtime.

### 2.3 Blueprint structure

The app uses function-based blueprints, keeping route logic and user-facing workflows grouped by concern.

#### `routes/auth.py`

Owns:

- registration (`/register`)
- password login (`/login`, `/password-login`)
- sign-out (`/logout`)
- session handling after successful authentication

It is responsible for username/password flows and is intentionally separate from the biometric sign-in flow.

#### `routes/face.py`

Owns:

- face enrolment UI and capture flow
- face re-registration
- face deletion
- anonymous face sign-in challenge flow
- per-frame verification requests
- liveness challenge state stored in the Flask session

This module acts as the HTTP boundary between the browser client and the biometric services. It receives JPG/PNG data URLs from the browser and returns JSON state or redirect responses.

#### `routes/dashboard.py`

Owns the authenticated dashboard, history, profile, and password-change pages. Every query is scoped to `current_user.id`, which is an important privacy boundary.

### 2.4 Domain services

The repository organizes behavior into services, with each service owning a narrow concern.

#### `services/auth_service.py`

Handles:

- username validation
- password hashing and verification
- user creation
- account lookup
- password change flows

It sits between Flask view code and the SQLAlchemy user model.

#### `services/login_service.py`

Handles audit-oriented authentication events. It records login attempts and computes login statistics, recent activity, and pagination for the history view.

#### `services/identity_service.py`

This is the biometric orchestration layer for enrolment and identification.

It is responsible for:

- staging face samples before finalization
- consistency checks within one registration run
- rejecting duplicates across users
- activating/deactivating samples atomically
- searching the candidate set against the active face index
- deleting biometric records and invalidating the cache

This file is the key bridge between:

- the raw computer-vision layer (`FaceService`)
- the search layer (`EmbeddingIndex`)
- the database models (`FaceData`, `User`)

#### `services/face_service.py`

This is the only module that imports and speaks to InsightFace. It encapsulates:

- decoding JPEG/PNG data URLs and raw bytes
- ensuring a single valid face is in the frame
- quality checks for blur, size, pose, proportion, and confidence
- extraction of a 512-dimension embedding from the model output
- L2 normalization so cosine similarity becomes a straightforward dot product
- optional head pose measurement for liveness orientation tasks

This code treats the browser as untrusted input and performs security checks at the server boundary.

#### `services/face_index.py`

This file is the face-search abstraction boundary. It defines the `EmbeddingIndex` protocol and ships with `InMemoryEmbeddingIndex`.

The current implementation:

- loads all active `face_data` rows into a cached NumPy matrix
- normalizes each row
- searches by matrix-vector product
- uses a cheap database stamp to detect when the active dataset changed
- invalidates the in-memory cache after enrolment or deletion

This makes the search strategy replaceable without touching the rest of the application. The module comment explicitly documents a future `pgvector` version.

---

## 3. Data model and storage

### 3.1 Core relational model

The database is centered on three tables, as declared in `database/schema.sql` and reflected in the SQLAlchemy models.

#### `users`

One row per account.

Fields include:

- `id`
- `username`
- `password_hash`
- `created_at`
- `updated_at`
- `is_active`

The user model also exposes derived properties such as `has_face`, `active_face_count`, and `login_count`.

#### `face_data`

One row per enrolled face sample. Each row stores:

- `user_id`
- `face_encoding` (stored as a JSON array of floats)
- `embedding_dim`
- `model_name`
- `det_score`
- `sample_index`
- `is_active`
- `image_path` (optional)
- `created_at`
- `updated_at`

The `face_embedding` attribute is mapped to the existing SQL column name `face_encoding` to preserve compatibility with older schema versions. The model intentionally uses JSON rather than binary or raw pickles; values are serialized with `json.dumps` and safely read with `json.loads`.

#### `login_logs`

Each authentication event is recorded as a log row with:

- `user_id` (nullable for unattributed failed attempts)
- `login_time`
- `login_method` (`face` or `password`)
- `success`
- `ip_address`
- `user_agent`
- `detail`

This is the audit trail for dashboard analytics and account-level history.

### 3.2 Database characteristics

The current design assumes PostgreSQL in production, while tests run on SQLite in memory. The configuration layer supports this by letting the app switch the SQLAlchemy URI and engine options per environment.

Relevant production features include:

- pool pre-ping
- connection recycling
- on-delete cascades for user cleanup
- explicit index usage for username lookup and user-history queries

The architecture is intentionally relational-first and not event-driven; user history and face data remain transactional and application-owned.

---

## 4. InsightFace pipeline and face matching

### 4.1 Model lifecycle

`FaceService.load()` is lazy and process-wide. It does the following:

1. reads the configured model name (`buffalo_l` by default)
2. resolves an appropriate model root
3. sets `INSIGHTFACE_HOME` if needed
4. imports `insightface.app.FaceAnalysis` locally
5. prepares the model with selected providers and detection size
6. stores the model instance on the service singleton

The service is purposely created once and cached with a lock to prevent double-load races.

### 4.2 Recognition and identity logic

The biometric flow is:

1. browser captures frame -> base64 JPG/PNG data URL
2. Flask view receives it as JSON
3. `FaceService.decode_frame()` converts it to OpenCV `BGR` image
4. `FaceService.analyse()` validates quality and extracts one face
5. `FaceService._raw_embedding()` returns a recognition vector from InsightFace
6. the vector is L2-normalized and saved to `face_data`
7. `identity_service.identify()` searches through the active embeddings
8. a candidate passes only when it is within threshold and clearly better than other users

This means the system treats verification as a thresholded nearest-neighbor search over normalized vectors, not a stored user-specific lookup.

### 4.3 Liveness challenge logic

Face sign-in does not simply compare one frame. It uses a challenge flow controlled by `services/liveness.py` and the API endpoints in `routes/face.py`.

This creates a stateful, browser-driven flow where:

- the server creates a challenge token and sequence
- the browser repeatedly sends frames
- the server asks for a head-turn or centered pose
- success is only granted after sequence completion plus biometric matching

This design is important because it raises the bar for presentation attacks without requiring a separate liveness service or distributed state system.

---

## 5. Browser client and UX flow

The browser is thin but actively involved in image acquisition and user guidance.

### JavaScript modules

- `static/js/camera.js` owns camera access and frame capture from `getUserMedia`
- `static/js/face_register.js` drives the face-enrolment cycle
- `static/js/face_login.js` drives the biometric sign-in challenge loop
- `static/js/main.js` and the templates wire the page-specific UI components and toasts

### Client/server contract

The client never receives raw embeddings or identity data. It receives:

- progress values
- instruction text
- challenge state
- success/fail messages
- redirect targets

This keeps biometric data on the server and limits the browser to innocuous status messages.

---

## 6. Mermaid architecture diagram

```mermaid
flowchart LR
    Browser[Browser / Web UI\nTemplates + JS camera flow] -->|HTTPS + JSON / form POST| Flask[Flask app\napp factory + blueprints]

    Flask --> Auth[Auth routes\npassword login / registration]
    Flask --> Face[Face routes\nregister + login + liveness]
    Flask --> Dashboard[Dashboard routes\nprofile + history]

    Flask --> Services[Services\nauth / identity / face / login]
    Services --> FaceSvc[FaceService\nInsightFace detection + embedding]
    FaceSvc --> Model[InsightFace model pack\nmodels/buffalo_l or buffalo_sc]

    Services --> Search[EmbeddingIndex\nInMemory search cache]
    Search --> Postgres[(PostgreSQL\nusers + face_data + login_logs)]
    FaceSvc --> Files[Optional face crops\nuploads/faces]

    Browser -->|Webcam frames| Camera[MediaDevices / canvas capture]
    Camera -->|data URL JPEG| Face

    Flask --> Security[Security layer\nCSRF + rate limiting + headers + session]
```

This is a container-level view of the current repository: browser, Flask application, database, model storage, and the external face-recognition engine.

---

## 7. Architectural risks in the current design

### 7.1 The face pipeline is tightly coupled to the web app

The design is intentionally simple, but it means a lot of logic sits in the same process as HTTP request handling. If the face model fails or the app becomes CPU-bound, user traffic and face processing share the same resource pool.

### 7.2 The in-memory index is convenient but not horizontally scalable

`InMemoryEmbeddingIndex` works well for a small to medium guest count, but it is process-local. Multiple app workers do not share a consistent memory index. The code compensates by reloading from the database, but that is still a single-process optimization layered on top of a relational source of truth.

### 7.3 The search strategy is intentionally replaceable, but not yet operationalized

The file comment already documents a `pgvector` alternative. That is a strong sign that the current architecture is a good prototype but not yet a production-grade biometric search layer.

### 7.4 The app uses a monolithic “everything in one process” model

Although the modules are separated by concern, the application is still a single Flask deployment whose route handlers participate directly in biometric verification, audit logging, and database mutation. This is easy to evolve but harder to isolate when operating at scale.

### 7.5 Identity and auth flows depend on global singletons

`get_face_service()` and `get_index()` are process-wide singletons. That gives fast access, but also hides stateful behavior in global objects and makes concurrency and testing assumptions less explicit.

### 7.6 Security is strong but still mostly app-local

The app has good internal protections (CSRF, session hardening, rate limiting, secret validation, and user-scoped data access), but the design does not yet include a formal secret manager, queue, or external observability pipeline.

### 7.7 Storage of embeddings in JSON text is portable but not ideal for scale

The current schema is pragmatic and compatible. It is a good portfolio-scale choice, but it is not the most operationally optimal design for large biometric datasets or high-throughput matching.

---

## 8. Proposed target architecture (incremental, no runtime behavior change)

The target architecture should preserve the current user-facing design while improving boundaries, operability, and future scalability. The goal is not a rewrite; it is an incremental refactor that keeps the same routes, templates, and API contracts.

### 8.1 Target design goals

1. Clearly separate HTTP, application logic, and infrastructure concerns.
2. Keep the current API contract with the browser unchanged.
3. Keep the same database schema and user stories until a deliberate migration is planned.
4. Allow the face-search backend to move from in-memory vector search to a database-backed index without changing the route layer.
5. Keep the liveness and verification flow fully server-side and stateful.

### 8.2 Target structure

A pragmatic target shape would be:

- `app.py` remains the application factory and runtime bootstrapper
- `routes/` stays the HTTP adapter layer only
- `services/` is split into clearer domain modules:
  - `auth_service.py` remains account/password domain logic
  - `biometric/face_detection.py` or `biometric/face_pipeline.py` wraps the InsightFace runtime
  - `biometric/verification.py` manages matching and ambiguity rules
  - `identity_service.py` becomes a domain orchestrator rather than a “grab bag” of logic
  - `audit_service.py` owns login/history aggregation
- `repositories/` or `data/` contains SQLAlchemy-specific access for `User`, `FaceData`, and `LoginLog`
- `interfaces/` or `contracts/` defines explicit `EmbeddingIndex`, `AuditStore`, and `FaceDetector` interfaces
- `infra/` or `config/` hosts deployment-specific settings for DB, env, and model mount paths

This preserves current behavior while making the responsibilities explicit.

### 8.3 Recommended incremental phases

#### Phase 1: define contracts and boundaries

- formalize interfaces around face detection and face search
- move all model- and database-specific logic behind repository/service boundaries
- keep the route layer as the only place that reads `request` and writes `response`

Outcome: the current behavior remains identical, but domain logic is easier to test and modify.

#### Phase 2: make the biometric index backend pluggable

- leave `EmbeddingIndex` as the interface
- add `DatabaseVectorIndex` or `PgVectorIndex` behind the same contract
- keep the app config as the switch point

This enables a progressive move from the current matrix cache to a database-native vector index without needing to rewire routes or templates.

#### Phase 3: isolate operational concerns

- add explicit startup health checks
- add structured logging around model load, failed matches, and database operations
- centralize secret management and environment validation
- add resource limits for model loading and detection workloads

This does not change the runtime flow; it improves operability and reduces surprise failures.

#### Phase 4: scalable deployment model

- run multiple workers behind a load balancer
- move biometric workloads behind a single consistent vector backend
- maintain session affinity where necessary for in-flight liveness challenges

This is the step where the current single-process architecture is evolved into a multi-worker deployment posture without changing the user experience.

---

## 9. Summary

FaceLogin 3.0 is a well-structured Flask application with clear module boundaries, a sensible app factory, strong server-side biometric logic, and a pragmatic PostgreSQL schema. The main architectural risk is not a bad design; it is that the app is intentionally compact and therefore mixes HTTP handling, biometric analysis, and persistence in a way that scales poorly beyond a single deployment.

The right target architecture is incremental and conservative:

- keep the current routes and user experience
- formalize service and repository boundaries
- hide the search strategy behind an interface
- treat the face engine as an operational dependency rather than a side effect of the request thread
- evolve toward a pluggable vector backend and multi-worker deployment when needed

That path keeps runtime behavior stable while making the codebase easier to operate, test, and scale.

## 9. Backend boundaries

The project should keep these boundaries explicit at every layer:

- HTTP boundary: route modules only read request data, validate payloads, and return responses. They are the network adapter boundary, not the domain logic owner.
- Service boundary: service modules own business rules, workflow orchestration, validation, and state transitions. They may call repositories or infrastructure helpers, but they do not depend on Flask request objects.
- Infrastructure boundary: config, environment detection, model loading, persistence, and deployment adapters live here. This layer knows about databases, filesystems, process state, and runtime capabilities.

Routes are HTTP adapters. Service logic remains domain code. Infrastructure code handles the runtime environment.

Services do not import routes. Repositories do not render templates. The top-level app factory is the only place that binds the runtime together.

This boundary policy keeps the codebase easier to test, easier to reason about, and safer to evolve without changing browser-facing behavior.

## 10. Summary
