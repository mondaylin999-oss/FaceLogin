# Concurrent enrollment regression tests

Task 128 simulates simultaneous samples, finalization, deletion and re-enrollment
against real PostgreSQL using isolated test schemas. **It adds tests, not fixes.**
Seven existing races were reproduced with the tests unmarked (7 failed, 3 passed).
They remain unresolved in application code.

## Running and interpreting results

Use the disposable local database from [postgres-tests.md](postgres-tests.md):

```bash
python -m pytest --postgres tests/test_concurrent_enrollment.py -rxX
```

Normal SQLite runs skip this file explicitly. PostgreSQL CI includes it on both
server versions and prints known-failure reasons. The expected current result is
**3 passed, 7 xfailed**, not ten passing concurrency checks. To reproduce the
unsafe invariants as ordinary test failures:

```bash
python -m pytest --postgres tests/test_concurrent_enrollment.py --runxfail --tb=short
```

Each actor has a separate Flask application context, SQLAlchemy session and
PostgreSQL backend connection. Barriers/events pause after actual database reads
or wait for a competing operation to finish. There are no timing sleeps and no
mocked database transactions. Python waits and database statement/lock waits are
bounded; session cleanup occurs in worker `finally` blocks before schema cleanup.
Only inference is synthetic (two orthogonal 512-dimensional vectors); image
storage and cross-account duplicate detection are disabled to isolate same-user
lifecycle races. These are service-level schedules, not browser/camera load tests
or tests of cross-account duplicate-identity protection.

Passing controls verify independent accounts cannot contaminate each other's
staging, sequential capture limits/consistency, and sequential re-enrollment
preserving the old profile until replacement followed by deletion.

## Unresolved findings

| ID | Controlled overlap | Observed result | Required safety property |
| --- | --- | --- | --- |
| ENROLL-RACE-01 | Two captures read two pending samples before either saves | Four samples stored with a target of three; both choose position two | Bound the count and allocate positions without stale-read collisions |
| ENROLL-RACE-02 | Two different synthetic identities both read empty staging | Both samples accepted into one run | Same-person consistency must survive concurrent first captures |
| ENROLL-RACE-03 | Both finalizers read the same pending/old rows; one commits first | Both report successful completion of the same run; stale deletion warning | Define and enforce safe single-completion or deliberate idempotency semantics |
| ENROLL-RACE-04 | Capture reads staging; deletion completes before capture saves | One inactive biometric row reappears | Outstanding pre-deletion captures must not recreate stored biometric data |
| ENROLL-RACE-05 | Capture reads old staging; restart clears it before capture saves | Old capture enters the new staging set | A restarted run must reject captures from its predecessor |
| ENROLL-RACE-06 | Capture reads staging; finalization completes before capture saves | One extra inactive row remains after successful completion | Captures must belong to the correct open run and not create orphan staging |
| ENROLL-RACE-07 | Finalizer reads rows; deletion removes them before activation | `StaleDataError` persistence failure rather than a safe domain rejection | Concurrent removal must fail safely without stale-row writes |

The rows that reappear in findings 04/06 are **inactive**; these tests do not show
that deletion restores a working face login. They do show that biometric storage
and run lifecycle expectations are violated. Finding 03 leaves the correct active
row count in this schedule, but exposes undefined replay/duplicate-completion
semantics. Do not equate every finding with the same security severity.

Read-then-write enrollment decisions are not serialized across workers, and there
is no persisted run generation binding outstanding captures to an open run.
Transactions alone do not prevent these particular interleavings. Remediation
should review per-user database locking, explicit persisted enrollment generations,
stale-run rejection, finalization semantics and appropriately scoped constraints.
That is a separate application/schema change, not implemented or deployed here.
Do not disable identity consistency or weaken matching thresholds as a workaround.

## Strict known failures

Each race is marked `xfail(strict=True, raises=EnrollmentRaceAssertion)` with its
finding ID. Only the specific safety invariant uses that exception. Ordinary
assertion failures in scenario setup/results, unexpected database faults, worker
timeouts and broken barriers are **not** accepted as known failures. The observed
`StaleDataError` is returned as an explicit `stale_write` outcome and rejected by
the safety assertion; it is not converted into a successful domain result.

An unexpected pass fails CI, requiring the marker to be removed/reviewed when the
race is fixed. If a fix serializes reads before these scheduling hooks, revise
the hook without forcing an impossible overlap under its new locks. Retain a
regression of the safety property. A green job containing these expected failures
does **not** establish concurrent enrollment safety or production readiness.
