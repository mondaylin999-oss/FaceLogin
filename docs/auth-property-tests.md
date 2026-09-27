# Authentication property tests (task 129)

Run `python -m pytest tests/test_auth_properties.py --tb=short -rxX` after
installing `requirements-dev.txt`. Hypothesis is a pinned development dependency.
The same tests run with isolated PostgreSQL fixtures using `--postgres`; see
[PostgreSQL testing](postgres-tests.md). CI runs them on PostgreSQL 16 and 18.

Generated inputs cover Unicode/ASCII usernames, whitespace, case, malformed JSON,
passkey credentials, password boundaries, tokens, external redirects, and signed
cookie/CSRF mutations. Explicit examples include Myanmar, confusable characters,
NUL and 4096-character values. Cookie tampering has an authenticated positive control.

Pure properties use at most 200 generated examples; HTTP properties use 24
(12 for account lookup and password verification, including cookie controls),
plus explicit examples.
Deterministic generation and no example database make runs repeatable for fixed
test, Python and library versions, not across versions. These bounded checks are
not exhaustive fuzzing or real authenticator verification. See the
[Hypothesis API](https://hypothesis.readthedocs.io/en/latest/reference/api.html).

Nested generated functions avoid suppressing fixture health checks. Each
stateful HTTP example gets a fresh browser and resets only the guarded in-memory
database or isolated PostgreSQL test schema. Accounts/tokens are synthetic;
pytest's existing breach-check guard prevents external password-breach requests.
No production credentials or real biometric samples are used.

## Unresolved findings

Three properties currently fail and are marked **strict xfail**:

| ID | Finding | Reproducer |
| --- | --- | --- |
| AUTH-PROP-01 | Non-object JSON returns HTTP 500 | POST `/api/passkey/login/options` with JSON `true` |
| AUTH-PROP-02 | Wrong-type redirect returns HTTP 500 | Same endpoint with `{"next": true}` |
| AUTH-PROP-03 | Timestamp conversion crashes; non-finite values bypass expiry | Internally signed ceremony with null, NaN or infinite `issued_at` |

Timestamp injection uses server-signed internal metadata. This does **not** show
an external attacker can forge cookies without the secret. Task 129 exposes
these defects but does not repair handlers. Only the safety invariant uses the
expected-failure exception; setup failures remain errors. A full fix causes
strict XPASS until its marker is removed. Inspect actual failures with:
`python -m pytest tests/test_auth_properties.py --runxfail --tb=short`.

Run the full suite for coverage. Concurrent enrollment findings remain separate;
passing generated examples alone does not establish production readiness.

Local focused verification on SQLite and PostgreSQL 18: **16 passed, 3 xfailed**
on each backend. The CI PostgreSQL 16/18 matrix is configured, not locally proven.
