# Real PostgreSQL integration tests

Task 127 adds an opt-in PostgreSQL mode to the shared application fixtures, plus
tests for PostgreSQL semantics that SQLite cannot establish. Normal pytest
continues to use SQLite; PostgreSQL-only tests are explicitly skipped in that
mode, not counted as successful real-server checks.

## Local setup

Install `requirements-dev.txt` in the project virtual environment. Use a
**disposable local PostgreSQL server**, not an existing application database,
production instance, Supabase URL, proxy, or pooled connection endpoint.

One option is a temporary Docker container. Choose an unused name and port;
the example credentials below are disposable test values, never production
secrets. No existing data volume is mounted:

```bash
docker run --rm --name facelogin-postgres-test -d -p 127.0.0.1:55432:5432 -e POSTGRES_USER=facelogin_test -e POSTGRES_PASSWORD=disposable-test-password -e POSTGRES_DB=facelogin_test postgres:18
docker exec facelogin-postgres-test pg_isready -U facelogin_test -d facelogin_test
```

Wait for the server to report ready. Set the dedicated test URL in the shell
where pytest runs. PowerShell:

```powershell
$env:TEST_POSTGRES_URL = 'postgresql+psycopg2://facelogin_test:disposable-test-password@127.0.0.1:55432/facelogin_test'
python -m pytest --postgres tests/test_postgres_integration.py tests/test_postgres_harness.py tests/test_database.py
```

For the same broader database/authentication checks as CI:

```bash
python -m pytest --postgres --tb=short -rxX tests/test_postgres_integration.py tests/test_postgres_harness.py tests/test_database.py tests/test_auth.py tests/test_face.py tests/test_security.py tests/test_sessions.py tests/test_passkey.py tests/test_service_branches.py tests/test_passkey_service_branches.py tests/test_session_service_branches.py tests/test_concurrent_enrollment.py
```

Stop only the container you created when finished:

```bash
docker stop facelogin-postgres-test
```

Because this container uses `--rm` and no data volume, its test data is discarded.
A native temporary local cluster is also supported. The local role needs
permission to create and drop its own schemas in the test database. Keep this
permission and credentials separate from production.

## Isolation and failure behavior

- `--postgres` requires `TEST_POSTGRES_URL`. Missing, invalid, remote, non-test,
  or query-parameter-bearing URLs fail before test execution. There is no SQLite
  fallback if PostgreSQL was requested.
- Only the psycopg2 driver, loopback hosts, and database names `facelogin_test`
  or `facelogin_ci_test` are accepted. Connection timeouts are bounded.
- Every shared app/strict-app fixture gets a fresh generated
  `facelogin_pytest_<32 hex digits>` schema. The connection search path contains
  only that schema, with UTC session timezone; `public` is not a fallback.
- Tests build ORM metadata in the isolated schema. Application pools are disposed
  before cleanup removes only the validated generated schema with `CASCADE`.
  Cleanup runs even after a test fails. If a runner is forcibly killed, schemas
  may remain; discard the disposable container/cluster rather than running broad
  cleanup SQL against another database.
- `DATABASE_URL` and legacy `TEST_DATABASE_URL` do not select a database for
  shared fixtures. Pytest also pins directly created testing apps to SQLite unless
  explicit fixture overrides are supplied. `--postgres` does **not** claim that
  every self-contained unit test using its own app or a mock uses PostgreSQL.
- Never point this harness at a live application database, even after renaming
  it to an accepted name. Name/host validation is a guard, not proof of ownership.

## What is verified

The selected existing tests exercise real PostgreSQL-backed registration,
password changes, sessions, login history, enrollment transactions, identity
lookup, passkey persistence, CSRF and rate-limit behavior. Added integration tests
assert the PostgreSQL dialect and isolated search path, timestamp timezone
round-trips, BYTEA/BIGINT/boolean storage, server-side foreign keys and cascades,
case-insensitive expression indexes, unique handles/credentials/session hashes,
VARCHAR and NOT NULL constraints, independent-connection visibility/rollback,
face-index refresh after external commits, and exact schema cleanup isolation.
Guard tests run without a server and reject unsafe URLs/schema names.

These tests validate ORM-created schemas, **not** the Supabase migration chain,
database/schema.sql installation, live Supabase RLS/roles, managed poolers,
production data, native inference, or real passkey signatures. Those need
separate checks and must not be inferred from a passing integration job.
[Concurrency tests](concurrent-enrollment.md) now reproduce seven unresolved
enrollment races as strict expected failures. A successful CI job containing
those failures does not establish concurrent enrollment safety.

## Continuous integration

`.github/workflows/postgres-integration.yml` runs the broader selection against
fresh PostgreSQL 16 and 18 service containers on main pushes, pull requests and
manual dispatch. The job has read-only repository permissions, pinned action
commits, a health-gated local database, no production secrets, and a 20-minute
timeout. It performs no deployment or migration of external databases.

Container networking/health setup follows the
[GitHub service-container guide](https://docs.github.com/en/actions/tutorials/use-containerized-services/create-postgresql-service-containers);
schema isolation follows PostgreSQL's
[search-path behavior](https://www.postgresql.org/docs/current/ddl-schemas.html).
