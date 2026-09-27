# verify/ — proving it actually works

See [authentication property tests](../docs/auth-property-tests.md) for generated
input checks and their unresolved findings.

See [image fuzz tests](../docs/image-fuzz-tests.md) for synthetic decoder and
face-endpoint payload checks, including their native-code/resource limits.

See [deterministic liveness tests](../docs/liveness-deterministic-tests.md) for
clock/random injection and the unresolved concurrent replay finding.

See [face-threshold regressions](../docs/face-threshold-regression.md) for the
stored synthetic matching corpus; these do not calibrate real biometric accuracy.

See [browser end-to-end tests](../docs/browser-e2e-tests.md) for real Chromium
registration, login, mocked-camera enrollment, face login, deletion and logout.

See [accessibility automation](../docs/accessibility-tests.md) for axe setup,
light/dark scans, manual-review results and the CI gate.

Four independent checks. Run them in this order; each one assumes the previous
one passed.

| Script | Needs | What it proves |
|---|---|---|
| `verify_setup.py` | nothing running | Python, packages, `.env`, PostgreSQL connection, schema, InsightFace model, folder permissions |
| `pytest` (project root) | nothing running | Automated tests for models, authentication, sessions, face pipeline, liveness, CSRF, and rate limiting |
| `verify_api.py` | the app running | The real HTTP routes, session handling and access control, over the network |
| `tune_threshold.py` | photos of real people | The right `FACE_DISTANCE_THRESHOLD` for **your** camera and lighting |

---

## 1. `verify_setup.py` — the environment

```bash
python verify/verify_setup.py
```

Prints one line per check. Exit code 0 means everything essential passed;
`WARN` lines are things you can live with (for example, InsightFace not
installed yet — password sign-in still works).

Typical first-run output when the database has not been created yet:

```
[FAIL]  Table 'users' is missing
         Fix: run database/schema.sql in pgAdmin 4 (or `flask init-db`).
```

## 2. `pytest` — the automated tests

```bash
python -m pytest          # from the project root
python -m pytest -v       # one line per test
python -m pytest tests/test_face.py -v
```

These need **no** PostgreSQL, **no** webcam and **no** downloaded model. The
shared application fixture uses SQLite in memory, and face route tests replace
`FaceService.detect` with a scriptable fake while exercising real JPEG decoding,
quality gates, cosine maths, search indexes and transactions. Passkey route tests
stub service outcomes; direct service tests inject controlled dependency/commit
failures and synthetic cryptographic-verifier results. See the
[service testing guide](../docs/testing.md) for the branch-coverage command,
covered contracts, and explicit limits.

For real-server database checks, see the
[PostgreSQL integration guide](../docs/postgres-tests.md). These are opt-in,
use a disposable local database, and also run in the dedicated CI workflow.

The [concurrent enrollment tests](../docs/concurrent-enrollment.md) reproduce
seven unresolved races. Their expected failures are not evidence of safety.

## 3. `verify_api.py` — the running application

```bash
# terminal 1
python app.py

# terminal 2
python verify/verify_api.py
python verify/verify_api.py http://127.0.0.1:8000     # a different port
```

Creates a throw-away account over real HTTP, walks the routes a browser would
hit, and checks that protected pages are protected and that no biometric field
name leaks into a page. It leaves the test account in the database and tells
you the SQL to remove it.

It deliberately does **not** enrol a face: that needs a real camera and a real
person. Before using face sign-in in production, manually test enrollment,
successful recognition, rejection of another person, and the password fallback
with the actual camera and lighting you will use.

## 4. `tune_threshold.py` — the number that matters most

```bash
python verify/tune_threshold.py samples/
```

where `samples/` looks like:

```
samples/
  alice/  a1.jpg a2.jpg a3.jpg a4.jpg a5.jpg
  bob/    b1.jpg b2.jpg b3.jpg b4.jpg
  carol/  c1.jpg c2.jpg c3.jpg
```

It measures the distance between pairs of photos of the **same** person and
pairs of photos of **different** people, prints both distributions and the
error rate at each candidate threshold, and recommends a value to put in
`.env`.

This is the single most valuable thing you can run before showing the project
to anyone. A threshold chosen by guesswork is why most face-login demos either
reject their own author or wave strangers through.
