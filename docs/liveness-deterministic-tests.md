# Deterministic liveness testing (task 131)

Run `python -m pytest tests/test_liveness_deterministic.py --tb=short -rxX`.
No sleeps, camera, model downloads or biometric samples are required.

`ChallengeStore(clock=..., rng=...)` now accepts a callable clock and an object
with `shuffle`. `create_random` uses that generator, serialized under its own
lock, and the HTTP challenge endpoint uses this method. Creation time, deadline,
expiry checks, purging and public countdowns share the injected clock. Standalone
sessions retain the system clock by default. Falsey injected dependencies are
honored; only `None` selects defaults.

Production defaults are unchanged: system wall time, `secrets.SystemRandom`
challenge ordering and `secrets.token_urlsafe(24)` tokens. There is no production
seed or clock override setting. Tests use manually advanced clocks and seeded or
scripted generators. The existing deadline semantics are preserved: an attempt
is live exactly at the deadline and expires immediately after it; TTL floors at
five seconds. Tokens remain random; tests compare sequences and token uniqueness,
not exact token strings.

## Coverage

- Identical seeded sequences, final frontal action, zero-count behavior and
  falsey dependency injection.
- Creation timestamps, fractional countdown, exact expiry boundary, time advancing
  between purge/lookup, embedding cleanup on purged expiry, TTL floors and
  oldest-session capacity eviction.
- Barrier-controlled concurrent creation/capacity and serialized RNG draws;
  concurrent discard is idempotent and leaves the token unavailable for replay.
  Thread scheduling does not determine which client gets which sequence; the
  assertion compares the multiset of serialized random draws.
- HTTP pose progression in a fixed order, no premature identity call, expired
  cookie refusal, restart invalidation, and completed-challenge cookie replay.
  Fresh request application contexts avoid Flask-Login's cached-user leakage.

HTTP tests substitute pose analysis and the final identity boundary. They test
the actual route/store lifecycle, not biometric recognition or a successful real
authentication. Existing face tests cover the real service persistence paths.

## Unresolved concurrent replay: LIVE-RACE-01

The store protects its dictionary, but returns shared mutable attempts without
locking their processing. Two requests using the same signed challenge cookie
can both load the last step before either discards it, then both reach final
identity processing. The regression forces that schedule with a barrier and an
event; it does not rely on timing sleeps. The first identity-boundary call waits
until the other request completes. No real session or user login is established
in this test because the identity boundary is substituted.

This safety property is a **strict known failure**, not a passing concurrency
guarantee. Only the duplicate-call invariant raises its expected-failure type;
unexpected timeouts, setup errors and HTTP failures still fail. Run with
`--runxfail` to expose the regression. Task 131 adds injection and tests; it does
not add atomic challenge consumption or a shared multi-worker challenge backend.
The prior [authentication defects](auth-property-tests.md) and
[enrollment races](concurrent-enrollment.md) also remain unresolved.

The file is included in the PostgreSQL 16/18 CI matrix. See
[PostgreSQL testing](postgres-tests.md) for isolated local test database setup.

Local focused results: **13 passed, 1 xfailed** on SQLite (three repeated runs)
and PostgreSQL 18. The configured remote PostgreSQL 16/18 CI matrix still needs
its own run; these local results do not establish multi-worker safety.
