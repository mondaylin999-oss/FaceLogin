# FaceLogin — developer guide

> **This is the technical guide.** If you just want to *use* the site — create
> an account, register your face, delete your data — read **[README.md](README.md)**
> instead.

A face-recognition authentication system built on Flask, PostgreSQL and
InsightFace, with a password fallback that always works, a full audit trail,
and a security model written down rather than assumed.

```
Python 3.11 · Flask 3 · SQLAlchemy 2 · PostgreSQL · InsightFace buffalo_l
OpenCV · ONNX Runtime · vanilla JS · 91 automated tests
```

---

## Contents

1. [What it does](#1-what-it-does)
2. [Install and run — quick reference](#2-install-and-run--quick-reference)
3. [PostgreSQL & pgAdmin 4 — the full guide](#3-postgresql--pgadmin-4--the-full-guide)
4. [Windows setup, step by step](#4-windows-setup-step-by-step)
5. [Configuration reference](#5-configuration-reference)
6. [Architecture](#6-architecture)
7. [How face recognition works here](#7-how-face-recognition-works-here)
8. [Tuning the threshold](#8-tuning-the-threshold)
9. [Liveness / anti-spoofing](#9-liveness--anti-spoofing)
10. [Database design](#10-database-design)
11. [Migrations](#11-migrations)
12. [API reference](#12-api-reference)
13. [Security model](#13-security-model)
14. [Privacy model](#14-privacy-model)
15. [Project layout, file by file](#15-project-layout-file-by-file)
16. [Testing](#16-testing)
17. [Scaling the face search](#17-scaling-the-face-search)
18. [Deployment](#18-deployment)
19. [Troubleshooting](#19-troubleshooting)
20. [Limitations & future work](#20-limitations--future-work)
21. [Screenshots](#21-screenshots)
22. [Putting it on GitHub](#22-putting-it-on-github)

---

## 1. What it does

A user registers with a username and a password, then enrols their face from
their webcam. Afterwards they can sign in either way:

- **Face** — the browser streams frames; the server detects a face, turns it
  into a 512-dimension embedding, searches **every enrolled account**, and
  signs in the best match if it clears both a distance threshold and a margin
  over the runner-up.
- **Password** — always available, and the only route in when the camera
  fails, the room is dark, or the device has no webcam.

Every attempt, successful or not, is written to `login_logs`. Users can read
their own history, re-enrol their face, and delete their biometric data.

**What makes this different from the usual face-login demo:**

| The usual demo | FaceLogin |
|---|---|
| Type a username, then match the face against that one account | The face alone decides who you are; the request never names a user |
| One threshold, guessed | Threshold **and** a runner-up margin, with a script that measures both from real photos |
| Accepts any frame with a face in it | Six quality gates before a frame counts, each with its own message |
| A still photo signs you in | Randomised head-turn challenges, verified server-side from head pose |
| Embeddings in the page, or in the API response | Embeddings never leave the server, and there is a test that asserts it |
| Re-enrolment deletes the old face first | New samples are staged; the old profile keeps working until the new one commits |
| "TODO: add error handling" | 91 tests, a self-check script, a doctor script and a live API checker |

---

## 2. Install and run — quick reference

Three steps. Full detail in sections 3 and 4.

```bat
:: 1) DATABASE — once
::    In pgAdmin 4: create a database called  face_login
::    then open database/schema.sql in the Query Tool and press F5.
::    (Already have the old face_login database? Use migrate_existing.sql.)

:: 2) PYTHON — core first, face stack second
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt          :: all prebuilt wheels, always works
pip install -r requirements-face.txt     :: may need a C++ compiler — section 2.1
copy .env.example .env
::    → edit .env: DATABASE_URL and SECRET_KEY

:: 3) RUN
python app.py
```

> **Two requirements files, on purpose.** `insightface` publishes no Windows
> wheel, so pip compiles it from source and fails on any machine without
> Microsoft C++ Build Tools. If both were in one file, that failure would abort
> the *entire* install and leave you with an empty venv and a baffling
> `No module named 'click'`. Split, the core always installs and the app always
> starts — with password sign-in — even when the face stack does not.

Then open **http://127.0.0.1:5000**.

macOS / Linux:

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-face.txt
cp .env.example .env      # then edit it
python app.py
```

### 2.1 Installing the face stack on Windows

If you saw this:

```
ERROR: Failed building wheel for insightface
ERROR: Could not build wheels for insightface, which is required to
       install pyproject.toml-based projects
```

**you were pinned to `insightface==0.7.3`.** That release is source-only on
PyPI: installing it compiles Cython and C++ extensions, which needs Microsoft
C++ Build Tools. pip stops at the first failure, so nothing else in the
requirements file installs either — which is why the next error is a baffling
`No module named 'click'`.

**The fix is a version floor, not a compiler.** `insightface` 1.0.0 dropped the
compiled extensions and publishes a pure-Python wheel:

```
insightface-1.0.1-py3-none-any.whl
```

`py3-none-any` means it installs on Windows, macOS and Linux, on any Python 3,
with no build step at all. The compiler-only extras (`cython`,
`albumentations`) moved to an optional `face3d` extra this project does not
use. `requirements-face.txt` therefore pins `insightface>=1.0.1,<2.0`.

```bat
venv\Scripts\activate
pip install -r requirements.txt          :: core — always works
pip install -r requirements-face.txt     :: face stack — no compiler needed
python verify\download_model.py buffalo_sc   :: 16 MB, or buffalo_l for 326 MB
python app.py
```

**Verified, not assumed:** insightface 1.0.1 with onnxruntime 1.25.0, loading
`buffalo_sc` through this project's own `FaceService`, produced 512-d
embeddings and 5-point keypoints on real photographs. The API this project
uses — `FaceAnalysis`, `.prepare()`, `.get()`, `face.bbox`, `face.kps`,
`face.det_score`, `face.normed_embedding` — is unchanged from 0.7.3.

<details>
<summary>If you are stuck on 0.7.3 for some other reason</summary>

| | Route | Cost | Trade-off |
|---|---|---|---|
| 1 | [Microsoft C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) → **Desktop development with C++** → install → **reboot** | 20–40 min, 2–7 GB | Official; fixes every future source build too |
| 2 | `conda install -c conda-forge insightface` | ~5 min | Needs Miniconda; moves you off plain venv |
| 3 | A community wheel, e.g. [hanamizuki-ai/pypi-wheels](https://huggingface.co/hanamizuki-ai/pypi-wheels/tree/main/insightface) | ~2 min | A third-party binary from an unofficial source |

</details>

### 2.2 Choosing a model pack

The Python package is not the model. InsightFace downloads a *model pack* the
first time it processes a face — 326 MB, in the middle of somebody's first
sign-in, and it fails outright with no internet. Fetch it once instead:

```bash
python verify/download_model.py buffalo_sc     # 16 MB
python verify/download_model.py buffalo_l      # 326 MB (the default)
python verify/download_model.py --list         # what is installed
```

It lands in `insightface_model/models/<name>/` inside the project.
`FaceService._resolve_model_root()` finds it there and passes it to
`FaceAnalysis(root=...)`, so nothing downloads at sign-in time and the app runs
completely offline. Copy that folder to another machine and it works there too.

| | size | detector | recogniser | head pose | embedding |
|---|---|---|---|---|---|
| **`buffalo_sc`** | 16 MB | SCRFD-500MF | MBF@WebFace600K | estimated from 5 keypoints | 512-d |
| **`buffalo_l`** | 326 MB | SCRFD-10GF | ResNet50@WebFace600K | measured from 3D landmarks | 512-d |

**Both output 512 dimensions**, so the column format, the stored embeddings and
the cosine maths are identical — you can switch packs without a schema change.
Accuracy differs, so re-measure after switching:

```bash
python verify/tune_threshold.py samples/
```

**One design consequence worth knowing.** `buffalo_sc` contains no landmark
model, so InsightFace sets no head pose — `getattr(face, "pose", None)` really
does return `None` there. That is exactly why `_measure_yaw()` takes the
*sign* of the yaw from the five detector keypoints and uses the pose estimate
only for the *magnitude*: the liveness challenges keep working on either pack,
and the sign convention cannot silently flip between them. There are four
tests covering both paths (`test_yaw_works_without_a_pose_estimate`,
`test_pose_magnitude_is_used_when_available`, and two more).

**A measured example.** Running this project's own pipeline on `buffalo_sc`
over six different faces, with three variants of each (original, mirrored,
downscaled + JPEG-recompressed):

```
genuine    n=  18  min=0.028  p05=0.033  median=0.071  p95=0.131  max=0.144
impostor   n= 135  min=0.737  p05=0.815  median=0.967  p95=1.036  max=1.048
```

A gap from 0.131 to 0.815 — the 0.50 default sits comfortably in the middle.
Do not read that as "0.50 is right for you": those genuine pairs are
augmentations of one photograph, not the same person on different days under
different light, so your real genuine distances will be larger. It does show
the pipeline and the maths are sound, and that a 16 MB pack separates
strangers perfectly well. Measure your own with `tune_threshold.py`.

> **Licence.** The InsightFace pretrained models are published **for
> non-commercial research purposes only**. That is why no pack is committed to
> this repository, and why `.gitignore` excludes `insightface_model/models/`.
> Check the upstream terms before shipping commercially.

## 3. PostgreSQL & pgAdmin 4 — the full guide

### 3.1 Create the database

1. Open **pgAdmin 4** and connect to your server (usually
   `PostgreSQL 18 → localhost`).
2. Right-click **Databases → Create → Database…**
3. **Database:** `face_login` — leave the owner as `postgres`. Save.

### 3.2 Create the tables

**If the database is empty:**

1. Select `face_login`, then **Tools → Query Tool**.
2. **File → Open**, choose `database/schema.sql`, press **F5**.
3. The output pane should list three tables and ten indexes.

**If you already have the older `face_login` database** with `users`,
`face_data` and `login_logs`:

1. Back it up first. It takes ten seconds:
   ```bat
   "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe" -U postgres -Fc face_login > face_login_backup.dump
   ```
2. Open `database/migrate_existing.sql` in the Query Tool and press **F5**.

`migrate_existing.sql` **adds** columns, indexes and constraints. It does not
drop a table, does not drop a column, and does not delete a row. Every account,
every embedding and every log entry survives. It is also idempotent — running
it twice changes nothing the second time.

What it adds:

| Table | New columns | Why |
|---|---|---|
| `users` | `updated_at`, `is_active` | Disable an account without deleting its history |
| `face_data` | `embedding_dim`, `model_name`, `det_score`, `sample_index`, `is_active`, `image_path`, `updated_at` | Staged enrolment, quality tracking, and detecting a model change |
| `login_logs` | `success`, `ip_address`, `user_agent`, `detail` | Record failures, not only successes |

It also rebuilds both foreign keys with `ON DELETE CASCADE`, so deleting a user
can never leave orphaned biometric rows behind, and adds a case-insensitive
unique index on `users.username` so `Alice` and `alice` cannot both exist.

If your existing data blocks one of those (two usernames differing only by
case, or a `login_method` value that is neither `face` nor `password`), the
migration **warns and continues** rather than failing halfway — the warning
tells you exactly which rows to fix and which statement to run afterwards.

### 3.3 Point the app at it

In `.env`:

```
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/face_login
```

If your password contains `@ : / # ?`, percent-encode it: `p@ss` → `p%40ss`.

### 3.4 Check it

```bat
python verify\verify_setup.py
```

or

```bat
set FLASK_APP=app.py
flask db-check
```

```
Database connection OK
  users      : 3
  face_data  : 15 active
  login_logs : 42
```

### 3.5 A dedicated role for production

Do not ship with the `postgres` superuser:

```sql
CREATE ROLE facelogin LOGIN PASSWORD 'a long random password';
GRANT CONNECT ON DATABASE face_login TO facelogin;
GRANT USAGE ON SCHEMA public TO facelogin;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO facelogin;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO facelogin;
```

Note what is missing: no `CREATE`, no `DROP`. Schema changes are deliberate
acts you perform yourself with `flask db upgrade`.

---

## 4. Windows setup, step by step

Assumes Windows 10/11, VS Code, PostgreSQL 18 and pgAdmin 4 already installed.

```bat
:: 1. Open the project folder
cd C:\path\to\FaceLogin

:: 2. Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate
:: The prompt should now start with (venv)

:: 3. Install the dependencies (a few minutes: onnxruntime is large)
python -m pip install --upgrade pip
pip install -r requirements.txt

:: 4. Create your .env
copy .env.example .env

:: 5. Generate a real secret key and paste it into .env
python -c "import secrets; print(secrets.token_hex(32))"

:: 6. Open .env in VS Code and set:
::       DATABASE_URL=postgresql://postgres:<your password>@localhost:5432/face_login
::       SECRET_KEY=<the value from step 5>
code .env

:: 7. Create the tables (pgAdmin 4, section 3) — or, from here:
set FLASK_APP=app.py
flask init-db

:: 8. Check everything
python verify\verify_setup.py

:: 9. Run it
python app.py
```

Expected output:

```
2026-09-06 14:02:11 INFO  [facelogin] FaceLogin started | env=development | debug=True |
    db=postgresql://postgres:***@localhost:5432/face_login | liveness=True | threshold=0.50
2026-09-06 14:02:11 INFO  [services.face_service] Loading InsightFace model buffalo_l
    (det_size=640, providers=CPUExecutionProvider)
2026-09-06 14:02:19 INFO  [services.face_service] InsightFace model buffalo_l ready.

  FaceLogin is running at  http://127.0.0.1:5000
  Press CTRL+C to stop.
```

Open **http://127.0.0.1:5000** — not `http://<your-LAN-ip>:5000`. The camera
API only works on `localhost`, `127.0.0.1` or real HTTPS. See
[deploy/README.md](deploy/README.md) for how to reach it from a phone.

### Useful CLI commands

```bat
set FLASK_APP=app.py

flask init-db              :: create the tables (safe on an existing database)
flask db-check             :: test the connection and count the rows
flask check-config         :: print the effective config, secrets redacted
flask create-user alice    :: create an account from the terminal
flask list-users           :: who exists, and who has a face profile
flask face-reindex         :: rebuild the in-memory face index
flask purge-face-images    :: delete stored crops past their retention period
```

---

## 5. Configuration reference

Everything is read from the environment via `.env` (see `config.py`). Nothing
sensitive is hard-coded, and nothing sensitive is logged: the startup line
prints the database URL with the password replaced by `***`.

### Core

| Variable | Default | Notes |
|---|---|---|
| `FLASK_ENV` | `development` | `development` \| `production` \| `testing` |
| `FLASK_DEBUG` | `1` in dev | Never `1` in production |
| `SECRET_KEY` | *(none)* | **The app refuses to start in production without a real one.** In development it generates a throwaway key and prints a loud warning. |
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/face_login` | |
| `MAX_CONTENT_LENGTH_MB` | `8` | A 960px JPEG data URL is ~120 KB, so this is generous |

### Face recognition

| Variable | Default | Notes |
|---|---|---|
| `FACE_DISTANCE_THRESHOLD` | `0.50` | Cosine distance; lower is stricter. **Measure it** — section 8 |
| `FACE_MATCH_MARGIN` | `0.05` | The winner must beat the runner-up (a different user) by this much |
| `MAX_FACE_SAMPLES` | `5` | Samples captured during enrolment |
| `MIN_FACE_SAMPLES` | `3` | Minimum before enrolment can be saved |
| `FACE_ENROLL_CONSISTENCY_MAX` | `0.75` | Samples in one run must be this close to each other |
| `FACE_REJECT_DUPLICATE_IDENTITY` | `true` | Refuse a face already enrolled elsewhere |
| `FACE_DET_SCORE_MIN` | `0.60` | Minimum detector confidence |
| `FACE_MIN_RATIO` / `FACE_MAX_RATIO` | `0.18` / `0.90` | Face size as a fraction of the frame's shorter side → "move closer" / "move back" |
| `FACE_BLUR_MIN_VARIANCE` | `45.0` | Variance of the Laplacian; `0` disables the blur check |
| `FACE_DET_SIZE` | `640` | Detector input size |

### InsightFace

| Variable | Default | Notes |
|---|---|---|
| `INSIGHTFACE_MODEL` | `buffalo_l` | `buffalo_l` (326 MB) or `buffalo_sc` (16 MB). Both are 512-d — section 2.2 |
| `INSIGHTFACE_ROOT` | *(blank)* | Model folder. Blank = use the project's `insightface_model/` if present, else InsightFace's default. Set it to run offline |
| `INSIGHTFACE_PROVIDERS` | `CPUExecutionProvider` | `CUDAExecutionProvider,CPUExecutionProvider` if you have set up GPU ONNX Runtime |
| `INSIGHTFACE_HOME` | *(blank)* | Legacy fallback; only used when neither of the two above applies |
| `FACE_EAGER_LOAD` | `true` | Load at start-up (slow boot, fast first login) or lazily |

> **Changing the recogniser invalidates every enrolled face.** `buffalo_sc`
> and `buffalo_l` both output 512 dimensions, so the *dimension* guard will not
> catch the swap — but the vectors come from different networks and are not
> comparable, so recognition quietly degrades. Treat a pack change as a
> re-enrolment event: tell users to re-register, or clear `face_data`. A pack
> with a different width (some third-party models are 128-d or 256-d) *is*
> caught: the index logs the mismatch and refuses to match rather than
> misbehaving.

### Liveness

| Variable | Default | Notes |
|---|---|---|
| `LIVENESS_ENABLED` | `true` | |
| `LIVENESS_CHALLENGE_COUNT` | `2` | Actions per attempt; the last is always "look at the camera" |
| `LIVENESS_TIMEOUT_SECONDS` | `45` | An attempt expires after this |
| `LIVENESS_YAW_THRESHOLD` | `16.0` | Degrees that count as "turned" |
| `LIVENESS_CENTER_YAW_MAX` | `10.0` | Degrees that count as "facing the camera" |
| `LIVENESS_INVERT_YAW` | `false` | Set `true` if your webcam mirrors in hardware and left/right feel reversed |
| `LIVENESS_MAX_ATTEMPTS` | `40` | Frames per attempt before it is abandoned |

### Security

| Variable | Default | Notes |
|---|---|---|
| `SESSION_COOKIE_SECURE` | `false` dev / `true` prod | **Must** be `true` on HTTPS |
| `SESSION_LIFETIME_MINUTES` | `60` | |
| `CSRF_TIME_LIMIT_SECONDS` | `7200` | |
| `SECURITY_HEADERS_ENABLED` | `true` | CSP, X-Frame-Options, Permissions-Policy… |
| `TRUSTED_PROXY_COUNT` | `0` | Number of reverse proxies in front. `0` means `X-Forwarded-For` is ignored — anyone can forge it otherwise |
| `RATELIMIT_ENABLED` | `true` | |
| `RATELIMIT_STORAGE_URI` | `memory://` | Use Redis with more than one worker |
| `RATELIMIT_LOGIN` | `10 per minute; 60 per hour` | |
| `RATELIMIT_FACE_LOGIN` | `20 per minute; 200 per hour` | |
| `RATELIMIT_REGISTER` | `5 per minute; 30 per hour` | |

### Privacy

| Variable | Default | Notes |
|---|---|---|
| `STORE_FACE_IMAGES` | `false` | Keep it false unless you have a documented reason |
| `FACE_IMAGE_RETENTION_DAYS` | `30` | `0` = keep forever |

---

## 6. Architecture

### 6.1 The pipeline

```
   Browser
   ┌──────────────────────────────────────────┐
   │  <video>  ← getUserMedia()               │
   │     │                                    │
   │     ▼  canvas.toDataURL("image/jpeg")    │
   │  camera.js  ──►  face_login.js           │
   └────────────────────┬─────────────────────┘
                        │  POST /api/face/login
                        │  { "image": "data:image/jpeg;base64,..." }
                        │  X-CSRFToken: ...
                        ▼
   ┌──────────────────────────────────────────┐
   │  routes/face.py         HTTP boundary    │
   └────────────────────┬─────────────────────┘
                        ▼
   ┌──────────────────────────────────────────┐
   │  services/face_service.py                │
   │    base64 → bytes → cv2.imdecode         │
   │    InsightFace.get()  (one shared model)  │
   │      ├── detection  → bbox, kps, score   │
   │      ├── pose       → yaw, pitch         │
   │      └── recognition→ 512-d embedding    │
   │    quality gates + L2 normalisation      │
   └────────────────────┬─────────────────────┘
                        ▼
   ┌──────────────────────────────────────────┐
   │  services/liveness.py                    │
   │    does this yaw satisfy the challenge?  │
   └────────────────────┬─────────────────────┘
                        ▼
   ┌──────────────────────────────────────────┐
   │  services/face_index.py                  │
   │    (N, 512) matrix @ probe = cosine sim  │
   │    cached; reloads when face_data changes│
   └────────────────────┬─────────────────────┘
                        ▼
   ┌──────────────────────────────────────────┐
   │  services/identity_service.py            │
   │    best distance ≤ threshold?            │
   │    AND beats runner-up by ≥ margin?      │
   └────────────────────┬─────────────────────┘
                        ▼
   ┌──────────────────────────────────────────┐
   │  PostgreSQL: users / face_data /         │
   │              login_logs                  │
   └────────────────────┬─────────────────────┘
                        ▼
            login_user()  +  LoginLog row
                        │
                        ▼
   { "success": true, "message": "...", "redirect": "/dashboard" }
```

### 6.2 Layers

Routes may import services. **Services never import routes.**

| Layer | Files | Responsibility |
|---|---|---|
| Entry | `app.py`, `wsgi.py`, `extensions.py` | Factory, extensions, logging, error handling, CLI |
| Config | `config.py` | One class per environment, everything from `.env` |
| Routes | `routes/` | HTTP only: parse, delegate, render or serialise |
| Services | `services/` | All the behaviour |
| Models | `models/` | Schema, relationships, serialisation of embeddings |
| Utils | `utils/` | Validation, security headers, JSON envelopes |

Inside `services/`:

| Module | Job |
|---|---|
| `face_service.py` | The **only** module that imports InsightFace. Decode, detect, quality-gate, embed, measure pose |
| `face_index.py` | Search. The pluggable layer — swap it for pgvector without touching anything else |
| `liveness.py` | The challenge state machine and its server-side store |
| `identity_service.py` | Enrol / identify / delete. Owns every `face_data` transaction |
| `auth_service.py` | Account creation and password verification |
| `login_service.py` | The audit trail |

### 6.3 The model is loaded once

`FaceAnalysis.prepare()` costs several seconds and a few hundred megabytes.
`get_face_service()` returns a process-wide singleton behind a lock, so two
simultaneous first requests cannot both build it. `insightface` is imported
*inside* `FaceService.load()`, not at module scope, so the test suite, the
Flask CLI and `import config` never pay for it.

If the model cannot be loaded, the app still starts. It logs

```
ERROR Face recognition is NOT available: <reason>
      Password sign-in still works. Fix the model, then restart.
```

and every face endpoint answers `503 engine_unavailable`. Password sign-in, the
dashboard and the history page are unaffected. A broken CV stack must never
take down authentication entirely.

---

## 7. How face recognition works here

### 7.1 From pixels to a vector

InsightFace's `buffalo_l` pack runs three models over each frame:

1. **Detection** (SCRFD) → bounding boxes, five keypoints, a confidence score.
2. **Landmarks** (3D 68-point) → head pose as `[pitch, yaw, roll]`.
3. **Recognition** (ArcFace R100) → a 512-dimension float32 vector.

ArcFace is trained so that vectors from the same person point in nearly the
same direction, and vectors from different people point elsewhere. Only the
*direction* carries identity, so we L2-normalise on the way out
(`FaceService._normalise`). After that, cosine similarity is a plain dot
product and

```
distance = 1 − (a · b)
```

runs from `0.0` (identical direction) through `1.0` (unrelated) to `2.0`
(opposite).

**The embedding is not a picture.** It is a point on a 512-dimension unit
sphere. There is no inverse function in this codebase and none is possible from
the stored data alone.

### 7.2 The quality gates

A frame has to survive six checks before it counts. Each raises a `FaceError`
with a code the JavaScript turns into a specific instruction:

| Code | Condition | What the user reads |
|---|---|---|
| `bad_image` | Not decodable, too large, too small, not colour | "The camera image could not be read." |
| `no_face` | Nothing detected above `FACE_DET_SCORE_MIN × 0.75` | "No face detected. Please look at the camera." |
| `multiple_faces` | More than one credible detection | "Multiple faces detected. Only one person should be visible." |
| `low_confidence` | Best detection below `FACE_DET_SCORE_MIN` | "The camera image is not clear enough…" |
| `too_far` / `too_close` | Face box outside `FACE_MIN_RATIO`…`FACE_MAX_RATIO` | "Please move closer." / "Please move farther away." |
| `blurry` | Variance of the Laplacian over the crop below `FACE_BLUR_MIN_VARIANCE` | "The image is blurry. Hold still and try again." |

Weak detections are filtered out *before* counting faces — otherwise a poster
on the wall becomes "multiple faces detected".

### 7.3 Enrolment

Five samples, each staged with `is_active = False`, then swapped in atomically.

```
POST /api/face/register/start      → discard any half-finished run
POST /api/face/register  × 5       → one frame each; validated and staged
POST /api/face/register/complete   → one transaction:
                                       delete the old active rows
                                       flip the staged rows to active
```

Two extra checks run on every staged sample:

- **Consistency.** Each sample must be within `FACE_ENROLL_CONSISTENCY_MAX`
  (0.75) of the ones already staged. Somebody stepping in front of the camera
  halfway through cannot get their face merged into your profile.
- **Uniqueness.** The face must not already belong to another account. One
  face, one identity — otherwise the margin check in section 7.4 would start
  refusing both of them.

Because the swap is a single transaction, an abandoned enrolment leaves nothing
usable behind, and a user re-enrolling keeps their working profile right up to
the moment the new one commits. **You cannot lock yourself out halfway through
re-registration.**

### 7.4 Identification

```python
result = identity_service.identify(probes)
```

1. Each probe is searched against the index; the best distance **per user** is
   kept.
2. Users are ranked by that distance.
3. Accept only if **both**:
   - `best_distance <= FACE_DISTANCE_THRESHOLD`, and
   - `runner_up_distance - best_distance >= FACE_MATCH_MARGIN`.
4. The account must exist and be active.
5. With liveness on, the final frontal frame must *also* match the chosen user
   on its own (`verify_against_user`). The turned-head frames prove liveness;
   they do not decide identity, because recognition degrades at high yaw.

Step 3's second condition is the one most implementations skip. Without it, two
similar faces produce a coin-flip: whichever happens to be 0.001 closer wins,
silently. With it, an ambiguous match is refused and logged as `ambiguous`, and
the user falls back to a password. **Fail closed.**

The request body never contains a username. Injecting one changes nothing —
there is a test that asserts exactly this
(`test_face_login_never_accepts_a_username_from_the_request`).

---

## 8. Tuning the threshold

`FACE_DISTANCE_THRESHOLD` is the single most important number in the project,
and 0.50 is a starting point, not an answer. Too high and strangers get in; too
low and your own users are rejected every time the light changes.

**Do not guess it. Measure it.**

```bash
python verify/tune_threshold.py samples/
```

with

```
samples/
  alice/  a1.jpg a2.jpg a3.jpg a4.jpg a5.jpg
  bob/    b1.jpg b2.jpg b3.jpg b4.jpg
  carol/  c1.jpg c2.jpg c3.jpg
```

Take the photos the way people will actually sign in: the same webcam, the same
room, on different days, glasses on and off. Five to ten per person, at least
three people.

Output:

```
Cosine distance distributions (0 = identical, 1 = unrelated)
------------------------------------------------------------------------
genuine    n=   40  min=0.081  p05=0.112  median=0.244  p95=0.389  max=0.441
impostor   n=  156  min=0.712  p05=0.783  median=0.981  p95=1.164  max=1.283

Error rates at candidate thresholds
------------------------------------------------------------------------
 threshold   false rejects   false accepts
      0.35            12.5%            0.0%
      0.40             5.0%            0.0%
      0.45             2.5%            0.0%
      0.50             0.0%            0.0%
      0.55             0.0%            0.0%
      ...
      0.75             0.0%            2.6%

Suggestion
------------------------------------------------------------------------
  Genuine pairs stay below 0.389 (95% of them).
  Impostor pairs stay above 0.783 (95% of them).
  There is a clean gap -- put the threshold in the middle of it:

      FACE_DISTANCE_THRESHOLD=0.59
```

**Reading it:**

- **A clean gap** between the two distributions means the system will work.
  Put the threshold in the middle, or nearer the genuine side if you would
  rather inconvenience users than admit strangers.
- **Overlapping distributions** mean some photos of different people look
  closer than some photos of the same person. No threshold fixes that — fix
  the photos: more light, face the camera, no heavy shadows, no motion blur.
- **A false accept is much worse than a false reject.** A rejected user types
  their password. An accepted stranger is in someone else's account. The
  script's own recommendation weights false accepts 10:1 for this reason.

Then verify by hand: sign in as yourself several times in different light, and
get a colleague to try signing in as you. Adjust by 0.05 at a time.

`FACE_MATCH_MARGIN` deserves the same treatment. If your `impostor` p05 and
`genuine` p95 are far apart, 0.05 is plenty. If they are close, raise it — the
cost is a few more password fallbacks, and the benefit is never signing anyone
in as the wrong person.

---

## 9. Liveness / anti-spoofing

### 9.1 What is implemented

`services/liveness.py` runs a randomised challenge-response:

1. `POST /api/face/login/challenge` picks `LIVENESS_CHALLENGE_COUNT` actions —
   the turns shuffled, always ending on `center` — and returns an opaque
   `challenge_id`.
2. The browser posts frames. For each one the server measures head yaw and
   decides whether the current action has been performed.
3. Only after every action has been observed is the identity decision made, and
   the *final, frontal* frame must match the chosen account on its own.

**Measuring yaw.** The magnitude comes from InsightFace's 3D pose estimate; the
**sign** always comes from the five keypoints — the nose's horizontal offset
from the eye-line midpoint, in eye-widths. The pose array's sign convention
differs between model packs, and a wrong sign would make "turn left"
impossible to pass. Deriving the sign from geometry we control removes that
class of bug entirely. `LIVENESS_INVERT_YAW=true` handles webcams that mirror
in hardware.

**Calibration differs between packs.** Measured on the same near-frontal face:
`buffalo_l`'s 3D pose reported a true yaw of **-1.7 deg**, while `buffalo_sc`'s
keypoint estimate (`ratio x LIVENESS_KPS_YAW_SCALE`, default 75.0) read
**-13.8 deg**. The keypoint mapping over-reads small angles, so the default
16-degree turn threshold is *more lenient* on `buffalo_sc` than on
`buffalo_l`. If you run `buffalo_sc` and want equal strictness, either raise
`LIVENESS_YAW_THRESHOLD` to about 30 or lower `LIVENESS_KPS_YAW_SCALE`. Both
are environment variables; neither is a magic number in the code.

**Where the state lives.** Embeddings are biometric data and must never reach
the browser, so they cannot go in Flask's signed-cookie session.
`ChallengeStore` keeps them in process memory keyed by a random 128-bit token,
with a hard expiry; the cookie carries only the token. This is also why a
multi-worker deployment needs sticky sessions — see
[deploy/README.md](deploy/README.md).

### 9.2 What it does and does not stop

| Attack | Result |
|---|---|
| Printed photograph | **Blocked** — cannot turn its head |
| Still image on a phone screen | **Blocked** — same reason |
| Replaying a recording of a previous sign-in | **Blocked in practice** — the actions are re-randomised each attempt |
| A prepared video of the target turning their head | **Not blocked** |
| A 3D-printed or silicone mask | **Not blocked** |
| A real-time deepfake fed through a virtual camera | **Not blocked** |

> **Say this out loud in any write-up of the project:** basic liveness
> detection is implemented, but FaceLogin is **not suitable as a high-security
> biometric authentication system without a dedicated anti-spoofing solution.**

### 9.3 Improving it later

`liveness.py` is deliberately self-contained: one `Challenge` dataclass, one
`evaluate()` function, one store with a three-method interface. To upgrade,
add a passive presentation-attack-detection model (Silent-Face-Anti-Spoofing,
MiniFASNet or a commercial PAD SDK) as a new check inside `evaluate()`, or as
a gate in `FaceService.analyse` — nothing else in the codebase changes.

Other worthwhile additions: a depth or IR camera; a texture/moiré check for
screen replay; challenge timing analysis (a real head turn takes 300–800 ms,
a video jump-cut does not).

---

## 10. Database design

### 10.1 The three tables

```
┌──────────────────────────┐
│ users                    │
├──────────────────────────┤
│ id            PK         │
│ username      UNIQUE     │◄────────┐
│ password_hash            │         │
│ created_at               │         │
│ updated_at               │         │
│ is_active                │         │
└──────────────────────────┘         │
         ▲                            │
         │ 1                          │ 1
         │                            │
         │ N                          │ N
┌────────┴─────────────────┐  ┌───────┴──────────────────┐
│ face_data                │  │ login_logs               │
├──────────────────────────┤  ├──────────────────────────┤
│ id            PK         │  │ id            PK         │
│ user_id       FK CASCADE │  │ user_id       FK CASCADE │
│ face_encoding TEXT (JSON)│  │ login_time               │
│ embedding_dim            │  │ login_method  CHECK      │
│ model_name               │  │ success                  │
│ det_score                │  │ ip_address               │
│ sample_index             │  │ user_agent               │
│ is_active                │  │ detail                   │
│ image_path               │  └──────────────────────────┘
│ created_at / updated_at  │
└──────────────────────────┘
```

**`users` → `face_data`** — one user, many samples (five by default).
`ON DELETE CASCADE`: deleting a user deletes their biometric data. There is no
code path that can leave an orphaned embedding.

**`users` → `login_logs`** — one user, many events. `user_id` is **nullable**:
a failed attempt that cannot be attributed to a real account is stored with
`NULL` rather than guessing.

### 10.2 Why the column is called `face_encoding`

The Python attribute is `face_embedding` because that is what it is. The SQL
column keeps the original name:

```python
face_embedding = db.Column("face_encoding", db.Text, nullable=False)
```

This is the whole reason the existing `face_login` database keeps working
untouched. Renaming it would have meant a destructive migration for no benefit.

### 10.3 Why TEXT + JSON

512 float32 values, serialised as a JSON array, rounded to six decimals
(cosine similarity moves by <1e-6 at that precision). About 6–9 KB per sample,
so ~40 KB per five-sample user — irrelevant at portfolio scale.

Why not something cleverer?

- **`bytea` / raw float32** — 2 KB instead of 8 KB, but unreadable in pgAdmin
  and endian-sensitive.
- **`pickle`** — a remote-code-execution primitive pointed at your database.
  Never.
- **`ARRAY(FLOAT)`** — PostgreSQL-only, so the test suite could no longer run
  on SQLite.
- **`pgvector`** — the right answer at scale, and the code is written so you can
  switch (section 17). It is an extra dependency this project does not yet need.

Reading always goes through `json.loads`, never `eval`. A row that fails to
parse is logged and skipped rather than breaking authentication for everyone —
there is a test for that (`test_index_survives_a_corrupt_row`).

### 10.4 Indexes

| Index | Table | Why |
|---|---|---|
| `ix_users_username` | `users` | Every password sign-in looks a user up by name |
| `ix_users_username_lower` (UNIQUE) | `users` | `Alice` and `alice` cannot both exist |
| `ix_face_data_user_id` | `face_data` | Profile page, deletion, re-enrolment |
| `ix_face_data_user_active` | `face_data` | The staged-vs-active split is queried constantly during enrolment |
| `ix_face_data_updated_at` | `face_data` | The index freshness check aggregates on it |
| `ix_login_logs_user_id` | `login_logs` | History is always filtered by user |
| `ix_login_logs_login_time` | `login_logs` | Ordered by time, and the 30-day statistics |
| `ix_login_logs_user_time` | `login_logs` | The composite the history page actually uses |

### 10.5 Transactions

- **Registration** — one commit. An `IntegrityError` from the unique index
  (someone took the name between the check and the commit) rolls back and
  returns "That username is already taken."
- **Enrolment** — one commit per staged sample, so a browser crash at sample
  four does not lose samples one to three. The final swap is a single
  transaction.
- **Deletion** — one transaction for the rows plus their image files.
- **Audit rows** — a failure to write a `LoginLog` is logged and swallowed. An
  audit-table problem must never stop a legitimate user from signing in.

Every service that writes wraps its commit in `try/except` with
`db.session.rollback()`. The global `SQLAlchemyError` handler in `app.py` rolls
back and returns a 503 page, so a dropped database connection produces "The
database is unavailable right now", not a traceback.

---

## 11. Migrations

Two paths, depending on where you are starting.

**A. You already have data.** Run `database/migrate_existing.sql` once in
pgAdmin 4 (section 3.2), then use Flask-Migrate for everything after that.

**B. Greenfield, with Flask-Migrate from the start:**

```bat
set FLASK_APP=app.py

flask db init                          :: once, creates migrations/
flask db migrate -m "initial schema"   :: generate from the models
flask db upgrade                       :: apply
```

Afterwards, whenever you change a model:

```bat
flask db migrate -m "add whatever"
flask db upgrade
:: and if it was wrong:
flask db downgrade
```

Commit the `migrations/` folder. It is the history of your schema.

`flask init-db` (plain `db.create_all()`) is the quick path for a first local
run; it creates missing tables and leaves existing ones alone. It does **not**
alter existing tables, so it is not a substitute for a migration.

> There is no instruction anywhere in this project to delete your database. If
> you ever do want a clean slate, `database/reset.sql` exists, is clearly
> marked destructive, and tells you to take a backup first.

---

## 12. API reference

### Pages

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/` | — | Redirect to dashboard or sign-in |
| GET, POST | `/login` | — | Sign-in page; POST does password sign-in |
| GET, POST | `/register` | — | Create an account |
| GET, POST | `/password-login` | — | The fallback form shown after a face failure |
| POST | `/logout` | ✔ | Sign out (POST only) |
| GET | `/face/register` | ✔ | Enrolment page |
| GET | `/face/login` | — | Camera sign-in page |
| GET | `/dashboard` | ✔ | Dashboard |
| GET | `/login-history` | ✔ | Paginated own history |
| GET | `/profile` | ✔ | Profile, face status, privacy controls |
| POST | `/profile/password` | ✔ | Change password |
| GET | `/privacy` | — | What is stored and why |

### JSON API

All `/api/` endpoints take and return JSON, require `X-CSRFToken`, and answer
with one of exactly two shapes:

```json
{ "success": true,  "message": "Face recognized", "redirect": "/dashboard" }
{ "success": false, "message": "Face not recognized", "code": "no_match" }
```

| Method | Path | Auth | Rate limit | Purpose |
|---|---|---|---|---|
| POST | `/api/face/register/start` | ✔ | — | Begin an enrolment run |
| POST | `/api/face/register` | ✔ | 60/min | Stage one frame |
| POST | `/api/face/register/complete` | ✔ | — | Commit the staged set |
| POST | `/api/face/register/cancel` | ✔ | — | Discard the staged set |
| POST | `/api/face/reregister` | ✔ | — | Start replacing an existing profile |
| POST | `/api/face/delete` | ✔ + password | — | Erase all biometric data |
| GET | `/api/face/status` | ✔ | — | Metadata about the caller's own samples |
| POST | `/api/face/login/challenge` | — | `RATELIMIT_FACE_LOGIN` | Start an attempt, get the first instruction |
| POST | `/api/face/login` | — | `RATELIMIT_FACE_LOGIN` | Submit one frame |

**Request body** for the frame endpoints:

```json
{ "image": "data:image/jpeg;base64,/9j/4AAQSkZJRg..." }
```

**Mid-challenge response:**

```json
{
  "success": true,
  "message": "Slowly turn your head to your LEFT.",
  "passed": true,
  "state": {
    "challenge_id": "9tK...", "step": 1, "total": 2, "complete": false,
    "action": "center", "instruction": "Look straight at the camera.",
    "hint": "Keep your head level and still.", "seconds_left": 38
  }
}
```

**Failure response:**

```json
{
  "success": false,
  "message": "Face not recognized.",
  "code": "no_match",
  "fallback_url": "/password-login?reason=face",
  "retry_url": "/face/login"
}
```

**Error codes:** `bad_image`, `no_face`, `multiple_faces`, `low_confidence`,
`too_far`, `too_close`, `blurry`, `inconsistent_face`, `already_registered`,
`not_enough_samples`, `enough_samples`, `no_match`, `liveness_failed`,
`challenge_expired`, `invalid_credentials`, `unauthorized`, `csrf_error`,
`rate_limited`, `engine_unavailable`, `database_unavailable`, `server_error`.

**Never in a response:** an embedding, a password hash, another user's
anything, a database identifier the caller does not own, a SQL string, or a
traceback.

---

## 13. Security model

### 13.1 Passwords

PBKDF2-SHA256, 600,000 iterations, per-user random salt, via
`werkzeug.security`. The plaintext is never stored, never logged, never sent
to the browser, and never appears in an API response. `User.to_public_dict()`
has no hash field, and there is a test asserting it.

An unknown username still runs a hash comparison against a dummy value
(`auth_service._burn_cycles`) so response timing does not turn the sign-in form
into a username oracle. Both "no such user" and "wrong password" return the
identical message, *"Incorrect username or password."*

**Policy** (`utils/validators.py`): ≥8 characters, letters plus at least one
number or symbol, at least 4 distinct characters, not on a common-password
list, not equal to the username, no leading or trailing space.

There is deliberately **no self-service password reset**. An email-based reset
is a second, weaker way into every account; on a system whose whole point is
authentication, that trade-off is not worth making silently. An administrator
resets passwords out of band.

### 13.2 The rule that matters most

> **Never implement:** *"enter any username, then compare the face only against
> that user's face."*

That design lets an attacker pick their victim and then brute-force a single
identity. FaceLogin's face sign-in endpoint accepts **no** identity claim at
all. It searches every enrolled account and lets the face decide. A `username`
injected into the request body is ignored, and a test proves it.

The 1:1 function `identity_service.verify_against_user()` exists only for the
optional "confirm it's really you" step on an already-authenticated session,
and is never reachable from an anonymous request.

### 13.3 Sessions

Flask-Login with `session_protection = "strong"`. Cookies are `HttpOnly`,
`SameSite=Lax`, and `Secure` in production. Sessions are permanent with a
60-minute lifetime. `/logout` is POST-only with a CSRF token, and clears the
session; a GET on `/logout` is a redirect, not an action, so a stray `<img>`
tag cannot sign anyone out.

`next=` redirects go through `is_safe_redirect_target()`, which rejects
anything not on this host — no open redirect.

### 13.4 CSRF

Flask-WTF `CSRFProtect` is on globally. Forms carry a hidden `csrf_token`;
AJAX sends `X-CSRFToken`, read from a `<meta>` tag by `main.js`. A missing or
stale token produces a friendly "Your session expired. Please reload the page."
— HTML for a form post, JSON `csrf_error` for the API. Four tests cover both
paths.

### 13.5 Rate limiting

Flask-Limiter, keyed on the client IP:

| Endpoint | Default |
|---|---|
| `POST /login`, `POST /password-login` | 10/min, 60/hour |
| `POST /api/face/login`, `/challenge` | 20/min, 200/hour |
| `POST /register` | 5/min, 30/hour |
| `POST /api/face/register` | 60/min |

Exceeding a limit returns 429 with the generic *"Too many attempts. Please wait
a minute and try again."* — HTML or JSON depending on the caller. With more
than one worker, point `RATELIMIT_STORAGE_URI` at Redis or the counters are
per-worker.

### 13.6 Security headers

Set on every response by `utils/security.py`:

```
Content-Security-Policy: default-src 'self'; script-src 'self' 'nonce-<random>';
    style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:;
    connect-src 'self'; form-action 'self'; frame-ancestors 'none';
    base-uri 'self'; object-src 'none'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(self), microphone=(), geolocation=(), payment=()
Cross-Origin-Opener-Policy: same-origin
Strict-Transport-Security: max-age=31536000; includeSubDomains   (HTTPS only)
Cache-Control: no-store, max-age=0                               (HTML only)
```

The CSP is strict on purpose: no CDN, no inline `<style>` attributes, no
`unsafe-inline`. Every script tag carries a per-response nonce. There is no
third-party origin in the entire application.

### 13.7 Input handling

Frames are size-capped twice (`MAX_CONTENT_LENGTH`, then a 6 MB frame ceiling),
base64-decoded defensively, and passed to `cv2.imdecode`, which returns `None`
rather than throwing on rubbish. Anything that is not a decodable colour image
of at least 120×120 is rejected as `bad_image`. Every database query goes
through SQLAlchemy's parameter binding — there is no string-built SQL anywhere.

### 13.8 Errors and logs

`app.py` registers handlers for 400/401/403/404/405/413/429, `CSRFError`,
`SQLAlchemyError` and the catch-all `Exception`. In production a traceback
never reaches the browser: the user gets `templates/error.html` (or a JSON
envelope), and the traceback goes to `logs/facelogin.log`, rotated at 2 MB with
five backups.

Logged: start-up, configuration summary (password redacted), authentication
successes and failures with the user id and method, enrolment events, ambiguous
matches, CSRF failures, database errors, unhandled exceptions.

**Never logged:** a password, a password hash, an embedding, a face image, or a
raw frame.

---

## 14. Privacy model

| Question | Answer |
|---|---|
| Is a photo stored? | No, by default. Frames are processed in memory and discarded. `STORE_FACE_IMAGES=true` opts in to audit crops, written **outside** `static/` with `secrets.token_hex(16)` filenames and deleted after `FACE_IMAGE_RETENTION_DAYS` |
| Can the embedding be reversed into a photo? | Not from what is stored. It is a point on a 512-d unit sphere with no inverse in this codebase |
| Does an embedding ever reach the browser? | No. `FaceData.to_safe_dict()` returns metadata only, and `test_no_endpoint_ever_returns_an_embedding` asserts that no page or API response contains one |
| Can a user delete their biometric data? | Yes — Profile → Delete my face data, password required, immediate and permanent |
| What happens on account deletion? | `ON DELETE CASCADE` removes the face data and the history with it |
| Can one user see another's history? | No. Every query is keyed by `current_user.id`; no route takes a user id from the URL |
| Is anything sent to a third party? | No. No CDN, no analytics, no cloud inference. The CSP forbids it at the browser level too |

The collection is minimal by design: a username, a password hash, N embeddings,
and one row per authentication attempt. There is no email address, no phone
number, no real name and no profile photo, because none of them are needed to
authenticate someone.

`/privacy` says all of this to the user in plain language, and reflects the
actual configuration of the running installation.

---

## 15. Project layout, file by file

```
FaceLogin/
├── app.py                  Application factory, logging, error handling, CLI
├── wsgi.py                 Production entry point (waitress / gunicorn)
├── config.py               Development / Production / Testing configuration
├── extensions.py           db, login_manager, csrf, limiter, migrate singletons
├── requirements.txt        Core dependencies — all prebuilt wheels
├── requirements-face.txt   InsightFace + ONNX Runtime, installed separately
├── .env.example            Every setting, documented, no real credentials
├── .gitignore              Secrets, biometric data, venv, caches, logs
├── pytest.ini              Test configuration
├── doctor.bat / .ps1 / .sh One-click setup + full self-check → doctor-report.txt
│
├── README.md               ← the guide for people who USE the site
├── README1.md              ← this file
│
├── models/
│   ├── user.py             User: hashing, has_face, login_count, to_public_dict
│   ├── face_data.py        FaceData: JSON (de)serialisation of embeddings
│   └── login_log.py        LoginLog + LoginMethod constants
│
├── routes/
│   ├── auth.py             /register, /login, /password-login, /logout
│   ├── face.py             /face/*, /api/face/* — enrolment and face sign-in
│   └── dashboard.py        /dashboard, /login-history, /profile, /privacy
│
├── services/
│   ├── face_service.py     The only InsightFace consumer. Decode → detect →
│   │                       quality-gate → embed → pose. Process-wide singleton
│   ├── face_index.py       Cosine search over a cached (N, 512) matrix.
│   │                       The layer you swap for pgvector
│   ├── liveness.py         Challenge sequence, evaluation, server-side store
│   ├── identity_service.py Enrol / identify / delete. Owns face_data writes
│   ├── auth_service.py     Registration, password verification, password change
│   └── login_service.py    The audit trail and the dashboard statistics
│
├── utils/
│   ├── validators.py       Username and password policy
│   ├── security.py         Security headers, CSP nonce, client IP, safe redirect
│   └── responses.py        The two JSON envelope shapes
│
├── templates/
│   ├── base.html           Shell: nav, flashes, footer, CSP nonces
│   ├── _flashes.html       Flash-message partial
│   ├── login.html          Face button + password form
│   ├── register.html       Account creation
│   ├── face_register.html  Enrolment: camera, sample dots, progress
│   ├── face_login.html     Camera sign-in: challenges, steps, fallback
│   ├── password_fallback.html   Shown after a face failure
│   ├── dashboard.html      Stat cards, account, recent activity
│   ├── login_history.html  Paginated table
│   ├── profile.html        Face status, deletion, password change
│   ├── privacy.html        The data disclosure
│   └── error.html          Every HTTP error, no tracebacks
│
├── static/
│   ├── css/style.css       Design system: tokens, dark mode, nav, cards, tables
│   ├── css/auth.css        Camera stage, guides, sample dots, challenge steps
│   ├── js/main.js          CSRF-aware fetch, toasts, status lines, local times
│   ├── js/camera.js        getUserMedia lifecycle, capture, error wording
│   ├── js/face_register.js Enrolment flow
│   ├── js/face_login.js    Sign-in flow and the frame loop
│   └── js/profile.js       Face-data deletion
│
├── database/
│   ├── schema.sql          Fresh install, for pgAdmin 4
│   ├── migrate_existing.sql  Upgrade the old database in place, non-destructive
│   └── reset.sql           Destructive reset, clearly marked
│
├── verify/
│   ├── verify_setup.py     Environment self-check
│   ├── verify_api.py       Live HTTP check against a running server
│   ├── tune_threshold.py   Measure FACE_DISTANCE_THRESHOLD from real photos
│   ├── download_model.py   Fetch a model pack into the project (offline-ready)
│   └── README.md           How and when to run each
│
├── insightface_model/      Model packs live here; nothing downloads at runtime
│   ├── models/<pack>/      e.g. buffalo_sc/det_500m.onnx + w600k_mbf.onnx
│   └── README.md           Which pack, where to put it, the licence
│
├── tests/
│   ├── conftest.py         Fixtures + the fake detector and fake frames
│   ├── test_database.py    Schema, relationships, cascade, serialisation
│   ├── test_auth.py        Registration, sign-in, sessions, route protection
│   ├── test_face.py        Quality gates, enrolment, identification, liveness
│   └── test_security.py    CSRF and rate limiting
│
├── deploy/README.md        waitress, gunicorn, nginx, TLS, workers, backups
├── uploads/faces/          Optional audit crops. OUTSIDE static/, never served
└── logs/                   Rotating application log
```

---

## 16. Testing

### 16.1 Running them

```bash
python -m pytest                    # all 91
python -m pytest -v                 # one line per test
python -m pytest tests/test_face.py -v
python -m pytest --cov=. --cov-report=term-missing
```

No PostgreSQL, no webcam, no model download: SQLite in memory, and only
`FaceService.detect` replaced by a scriptable fake. JPEG decoding, the quality
gates, the cosine maths, the search index, the transactions and every HTTP
route are the real code.

### 16.2 What is covered

**`test_database.py`** — connection; the three tables; indexes on the hot
columns; username uniqueness including case-insensitivity; embedding JSON
round-trip; the column really being named `face_encoding`; a corrupt embedding
raising a clear error; `to_safe_dict` never containing the vector; cascade
delete; the `login_method` CHECK constraint; failed attempts with a NULL user.

**`test_auth.py`** — hashing and salting; no hash in the public dict; the
username and password policies; registration and duplicate rejection; failed
registration leaving no partial rows; correct and incorrect password sign-in;
identical messages for "unknown user" and "wrong password"; disabled accounts;
case-insensitive sign-in; the password fallback page; open-redirect blocking;
logout; POST-only logout; every protected page redirecting; the API returning
JSON 401 instead of a redirect; one user not seeing another's history; password
change; security headers; no traceback in an error page.

**`test_face.py`** — cosine distance maths and normalisation; decoding rubbish
and decoding a real JPEG; all six quality gates; enrolment staging and
activation; the minimum-sample rule; a different person mid-enrolment; a face
already owned by another account; re-registration keeping the old profile until
commit; enrolment requiring authentication; identification across several
users; unknown faces; ambiguity refusal; the threshold actually being honoured;
disabled accounts not matching; face sign-in over HTTP and its log row; the
"not recognized" response and its fallback URL; a failed face login never
creating an account; **an injected username being ignored**; liveness passing
only when every challenge is met; a still face never passing a turn challenge;
stale challenges; the sequence always ending frontal; deletion requiring a
password; password sign-in still working after deletion; **no endpoint ever
returning an embedding**; face status returning metadata only; cascade on user
deletion; the index picking up new enrolments without a restart; the index
surviving a corrupt row.

**`test_security.py`** — form POST without a CSRF token rejected; with a valid
token accepted; AJAX without `X-CSRFToken` rejected; with it accepted; no
traceback on a CSRF failure; password sign-in, face sign-in and registration
all rate-limited; the rate-limited API answering JSON.

### 16.3 Manual checklist (needs a real camera and a real person)

The camera cannot be automated. Walk this once before showing the project:

- [ ] Enrol five samples; each shows *"Face captured successfully (n of 5)."*
- [ ] The camera light goes out after **Save my face profile**.
- [ ] Cover the camera → *"No face detected."*
- [ ] Get a second person in frame → *"Multiple faces detected."*
- [ ] Sit far away → *"Please move closer."*; lean right in → *"Please move farther away."*
- [ ] Sign out, then sign in by face. Both challenges are prompted and pass.
- [ ] Hold up a **printed photo** of yourself → the turn challenge never passes.
- [ ] Get somebody unenrolled to try → *"Face not recognized."* with both buttons.
- [ ] Use the password fallback from that screen → dashboard, method `password`.
- [ ] The dashboard shows the right method and time for each.
- [ ] Login history shows both, and the failed attempt.
- [ ] Re-register your face; the old profile works right up until you save.
- [ ] Delete your face data with the wrong password → refused; with the right one → gone.
- [ ] Sign in with your password afterwards — still works.
- [ ] Deny camera permission in the browser → a clear message, not a hang.
- [ ] Open the app on a phone over HTTPS and repeat the face sign-in.

---

## 17. Scaling the face search

The shipped `InMemoryEmbeddingIndex` keeps every active embedding in one
`(N, 512)` float32 matrix and answers a query with a single matrix-vector
product. Because the rows are L2-normalised, that product *is* the cosine
similarity.

**Cost:** the matrix is `N × 512 × 4` bytes — 2 MB per thousand samples, so 200
users at five samples each is about 2 MB and a lookup well under a millisecond.
It is fine to five figures of users.

**Freshness across workers.** Each search first runs one cheap aggregate:

```sql
SELECT COUNT(*), MAX(updated_at) FROM face_data WHERE is_active;
```

If that fingerprint changed, the matrix reloads. A purely in-process cache
would go stale the moment another worker enrolled somebody; this does not.

### Switching to pgvector

Everything that needs "who is this?" goes through the `EmbeddingIndex`
protocol — three methods. Only this file changes.

```sql
CREATE EXTENSION IF NOT EXISTS vector;
ALTER TABLE face_data ADD COLUMN embedding vector(512);
UPDATE face_data
   SET embedding = face_encoding::json::text::vector;   -- one-off backfill
CREATE INDEX ON face_data USING hnsw (embedding vector_cosine_ops);
```

```python
class PgVectorEmbeddingIndex:
    def search(self, probe, top_k=5):
        rows = db.session.execute(text("""
            SELECT user_id, id, embedding <=> :probe AS distance
              FROM face_data
             WHERE is_active
          ORDER BY distance
             LIMIT :k
        """), {"probe": list(map(float, probe)), "k": top_k}).all()
        return [Candidate(r.user_id, r.id, float(r.distance)) for r in rows]

    def invalidate(self):
        pass  # the database is the index
```

Point `get_index()` at it. `<=>` is pgvector's cosine-distance operator, so the
numbers mean exactly the same thing and **no threshold has to be retuned**.

Beyond that: Milvus, Qdrant or FAISS if you reach millions of identities. Do
not add that infrastructure before you need it.

---

## 18. Deployment

The full guide is **[deploy/README.md](deploy/README.md)**. The three things
that catch people out:

1. **HTTPS is not optional.** `getUserMedia()` is refused outside a secure
   context. `http://localhost` is the only exception, and it does not extend to
   the phone on your desk.
2. **More than one worker breaks liveness** unless you use sticky sessions or
   move `ChallengeStore` to Redis, because the challenge state is in process
   memory (by design — it holds embeddings, which cannot go in a cookie). The
   same applies to rate-limit counters.
3. **Each worker loads its own copy of the model** — 300–400 MB of RAM. Size
   the machine, or stay at one worker with several threads.

```bat
:: Windows
set FLASK_ENV=production
waitress-serve --listen=127.0.0.1:8000 wsgi:app
```

```bash
# Linux
FLASK_ENV=production gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 60 wsgi:app
```

---

## 19. Troubleshooting

Every entry below is something the code reports explicitly. Start with
`doctor.bat`, or `python verify/verify_setup.py`.

**`SECRET_KEY is missing or is still the placeholder value`**
Generate one — `python -c "import secrets; print(secrets.token_hex(32))"` — and
put it in `.env`. In production the app refuses to start; in development it
uses a throwaway key and warns loudly (sessions die on every restart).

**`Cannot connect to the database`**
PostgreSQL is not running, or `DATABASE_URL` is wrong. Check the service in
`services.msc`, then the user, password, host, port and database name. Percent-
encode special characters in the password. Confirm with `flask db-check`.

**`Table 'users' is missing`**
Run `database/schema.sql` in pgAdmin 4, or `flask init-db`.

**`face_data is missing columns: is_active, updated_at`**
You are on the old schema. Run `database/migrate_existing.sql`.

**`Could not prepare the InsightFace model 'buffalo_l'`**
The model pack is missing. Fetch it once — `python verify/download_model.py
buffalo_l`, or `buffalo_sc` for a 16 MB pack — and it lands in
`insightface_model/models/`, where the app finds it without any download at
sign-in time. The error message names the exact folder it looked in. Password
sign-in works meanwhile; face endpoints return 503.

**`ModuleNotFoundError: No module named 'insightface'`**
The venv is not activated, or `pip install -r requirements.txt` did not finish.
`venv\Scripts\activate`, then reinstall.

**`ERROR: Failed building wheel for insightface`**
You are installing `insightface==0.7.3`, which is source-only. Use
`insightface>=1.0.1` — it ships a pure-Python wheel and needs no compiler.
`requirements-face.txt` already pins that floor; if you pinned 0.7.3 yourself,
change it. The core install is a separate file precisely so this cannot break
everything else: `pip install -r requirements.txt` and the app starts with
password sign-in regardless. Section 2.1 has the detail.

**`ModuleNotFoundError: No module named 'click'` (or `flask`, or `dotenv`)**
The install aborted before it finished, so the venv is empty or partial. Almost
always a knock-on effect of the insightface build failure above: pip stops at
the first failure and installs nothing. Fix:

```bat
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

**pip cannot find a wheel for onnxruntime at all**
You are on Python 3.13. Install 3.11 or 3.12, delete `venv`, start again.

**The camera never starts**
Open `http://127.0.0.1:5000`, not the LAN IP. Check the padlock icon for a
blocked permission. Close anything else using the webcam.

**Face sign-in never recognises anyone**
Check that enrolment actually saved: `flask list-users` should show `face yes`.
Then measure your threshold with `verify/tune_threshold.py` — the default may
be too strict for your camera.

**Face sign-in recognises the wrong person**
Lower `FACE_DISTANCE_THRESHOLD` and raise `FACE_MATCH_MARGIN`. Then measure
properly with `tune_threshold.py`. Look for `Ambiguous face match rejected` in
`logs/facelogin.log` — that is the margin doing its job.

**"That sign-in attempt timed out. Please start again."**
Either the 45-second window expired, or you are running several workers without
sticky sessions (section 18).

**`Embedding dimension mismatch: stored=512 probe=256`**
`INSIGHTFACE_MODEL` changed. Everyone must re-enrol; the index refuses to match
across models rather than misbehaving.

**Everything worked, now every request is 429**
Rate limiting. Wait a minute. To test freely, set `RATELIMIT_ENABLED=false` in
development only.

**Inline styles or scripts do not apply**
The CSP forbids them. Put styles in `static/css/`, and give any `<script>` tag
`nonce="{{ csp_nonce }}"`.

---

## 20. Limitations & future work

**Known limitations**

- **Liveness is basic.** Blocks photos and phone screens; does not block a
  prepared video, a mask or a deepfake.
- **Challenge state is per-process.** Multi-worker needs sticky sessions or a
  shared store.
- **Linear search.** Fine to five figures of samples; use pgvector beyond that.
- **CPU inference is ~0.3–1.5 s per frame** with `buffalo_l`, which is why the
  frame loop paces itself at ~750 ms. `buffalo_sc` is several times faster and
  is the better choice on a modest laptop.
- **No password reset by email**, deliberately (section 13.1).
- **No account lockout**, only rate limiting — lockout is a denial-of-service
  vector against a named user.
- **Recognition degrades** with heavy backlighting, extreme angles, masks, and
  across large appearance changes. The password fallback exists for exactly
  these cases.
- **No admin interface.** Account management is CLI + SQL.

**Worth building next**

1. A real presentation-attack-detection model (the clean win — section 9.3).
2. TOTP as a second factor for face sign-in on sensitive accounts.
3. An admin blueprint: list users, disable accounts, review failed attempts.
4. pgvector, when the user count justifies it.
5. Per-user adaptive thresholds — some faces are simply more distinctive.
6. WebSocket streaming instead of POST-per-frame, to cut latency.
7. An account-deletion endpoint (the cascade already works; only the UI is
   missing).
8. Structured JSON logging into an existing observability stack.

---

## 21. Screenshots

Take these on your own machine and drop them in `docs/screenshots/`, then
uncomment the block below. Real screenshots of a real run are the single most
persuasive thing on a portfolio README.

Recommended shots:

| File | What to capture |
|---|---|
| `01-login.png` | The sign-in page with both options |
| `02-register.png` | Account creation |
| `03-face-register.png` | Enrolment mid-run: camera on, three of five dots filled |
| `04-face-login.png` | Sign-in with a challenge prompt visible over the video |
| `05-not-recognized.png` | The failure state with both fallback buttons |
| `06-dashboard.png` | The dashboard with real statistics |
| `07-login-history.png` | The history table, face and password rows |
| `08-profile.png` | The profile page with the deletion control |
| `09-mobile.png` | The dashboard at phone width |

```markdown
<!--
| Sign in | Face enrolment |
|---|---|
| ![Sign in](docs/screenshots/01-login.png) | ![Enrolment](docs/screenshots/03-face-register.png) |

| Face sign-in | Dashboard |
|---|---|
| ![Face sign-in](docs/screenshots/04-face-login.png) | ![Dashboard](docs/screenshots/06-dashboard.png) |
-->
```

---

## 22. Putting it on GitHub

### Before the first commit

```bat
git status
:: .env must NOT be listed. If it is, stop and check .gitignore.

git check-ignore -v .env
:: → .gitignore:6:.env    .env
```

Confirm none of these are staged: `.env`, `venv/`, `uploads/faces/*`,
`logs/*.log`, `doctor-report.txt`, `*.onnx`.

```bat
git init
git add .
git commit -m "FaceLogin: face recognition authentication with password fallback"
git branch -M main
git remote add origin https://github.com/<you>/facelogin.git
git push -u origin main
```

### If you have already committed a secret

Rotating it is the only real fix — a pushed secret is public forever.

```bat
:: 1. Generate a new SECRET_KEY and change your PostgreSQL password.
:: 2. Then, optionally, scrub the history:
pip install git-filter-repo
git filter-repo --path .env --invert-paths --force
git push --force
```

### Making the repository read well

- **Pin `README.md` in the description** — "Face recognition sign-in built with
  Flask, PostgreSQL and InsightFace, with a password fallback and 91 tests."
- **Topics:** `flask`, `postgresql`, `face-recognition`, `insightface`,
  `opencv`, `authentication`, `biometrics`, `python`.
- **Screenshots at the top of this file** (section 21). Do it.
- **A short demo GIF** of enrolment → face sign-in → dashboard is worth more
  than another paragraph.
- **Do not commit a face dataset.** Even your own. `.gitignore` already blocks
  `uploads/faces/`, `*.npy` and `*.onnx`.
- **Add a LICENSE** — MIT is the usual choice for a portfolio project.
- **Wire up CI.** `.github/workflows/tests.yml`:

```yaml
name: tests
on: [push, pull_request]
jobs:
  pytest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      # The suite needs no PostgreSQL and no model, so the CV stack is skipped.
      - run: pip install Flask Flask-SQLAlchemy Flask-Login Flask-WTF Flask-Limiter
                         Flask-Migrate python-dotenv numpy opencv-python-headless pytest
      - run: python -m pytest -q
```

A green badge on a face-recognition project is unusual, and interviewers
notice.

---

*Face recognition is the convenience. The password is the guarantee. Build it
so that losing the first never costs anyone the second.*
