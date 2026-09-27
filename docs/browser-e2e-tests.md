# Browser end-to-end tests (task 133)

```text
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m pytest --browser-e2e tests/test_browser_e2e.py --tb=short
```

On Linux, install browser system dependencies with
`python -m playwright install --with-deps chromium`. See the
[official browser setup guide](https://playwright.dev/python/docs/browsers).
The dedicated GitHub Actions workflow runs headless Chromium on Python 3.11.

Browser tests are opt-in. Ordinary pytest skips them without importing Playwright
or requiring its browsers; opted-in runs fail if tooling or Chromium is missing.
Optional dependencies stay out of production requirements.

Each test creates its own file-backed SQLite database under pytest's temporary
directory, a local WSGI server bound only to `127.0.0.1` on an ephemeral port,
and a new browser context. Existing database environment variables cannot select
the test database. Browser requests outside that server are blocked. There are
no production accounts, images, credentials or real camera access.

## What stays real

Chromium loads real templates, CSS and JavaScript and submits actual HTTP forms
and fetches. CSRF and security headers remain enabled. Password hashing,
registration, identification, embedding persistence, deletion, audit records,
session rotation/revocation and logout are the production implementations.
Assertions check browser navigation, UI progress, HTTP outcomes and database
state. Unexpected page exceptions or HTTP 5xx responses fail the test.

Only camera input and model detection are substituted: Chromium supplies a
synthetic video device; the detector returns one synthetic embedding and a
frontal pose. Real canvas JPEG capture/decoding still occurs. Blur rejection is
disabled for this test video; separate image/quality tests cover those gates.
Liveness uses one real frontal challenge, not the full randomized head-turn
sequence. These tests do not establish biometric accuracy or anti-spoofing.
Rate limiting is disabled to keep flows independent of timing; dedicated
security tests cover it. Browser storage state, traces and credentials are not
exported. Teardown closes browser/context/server and disposes database handles;
temporary database files are managed by pytest, not production migrations.

## Covered flows

1. UI registration establishes an authenticated session and stores a real hash.
2. Logout, then password login, reaches the dashboard through the real form.
3. Simulated camera enrollment captures three samples and saves the face profile.
4. Logout and face login completes the frontal challenge and records a face login.
5. Profile deletion rejects an incorrect password without deleting rows, then
   accepts the correct password and removes all face rows.
6. Logout revokes remaining sessions; the protected dashboard redirects to login.
7. A separate negative flow rejects wrong-password login and a CSRF-less browser
   fetch without creating face data or an active session.

This is Chromium on SQLite, not Firefox/WebKit, production hosting or PostgreSQL
browser coverage. The separate PostgreSQL suite covers database-specific paths.
Existing authentication, enrollment and concurrent-liveness known failures are
not resolved by browser coverage.

Local headless Chromium results: **2 passed** in each of three repeated runs.
Without `--browser-e2e`, both are explicitly skipped. The Linux CI workflow is
configured; these Windows results do not confirm its remote run.
