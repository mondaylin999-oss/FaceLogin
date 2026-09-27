# Face-threshold regression tests (task 132)

Run `python -m pytest tests/test_face_threshold_regression.py --tb=short` after
installing `requirements-dev.txt`.

The checked-in corpus is `tests/fixtures/face_thresholds.json`. It contains four
hand-authored sparse 512-dimensional unit vectors and 16 frozen decision cases.
These are mathematical basis vectors, not model outputs or real biometrics.
Owner labels are anonymous synthetic identifiers; no camera, model download,
production account or external service is used.

The basis, orthogonal, opposite and four-component half vectors have exact
float32 values and distances 0, 1, 2 and 0.5. They survive the existing six-decimal
database serialization exactly. This avoids fragile boundary assertions based
on approximately normalized random vectors. Expected distances and decisions
are stored independently of production matching code; the corpus is not
regenerated from that code during testing.

## Pinned contracts

- Identification accepts distance equal to the threshold; values above it fail.
- The other-owner margin is inclusive; a gap below the margin is ambiguous.
- Tied owners fail closed with a positive margin, while duplicate samples from
  one owner do not become a competing owner.
- Staged samples are excluded, inactive accounts are refused, and empty probes
  or no active samples return their specific refusal reasons.
- Multiple probes retain best-per-owner distances; competing exact owners remain
  ambiguous, not silently assigned to one owner.
- Every stored case runs against real database rows and cold, warm and explicitly
  invalidated caches, pinning winner, reason, best distance and runner-up distance.
- Independent scalar dot products, database round trips and positive scaling
  check the distance math; final 1:1 verification and enrollment conflict checks
  use the same inclusive threshold and exclude staged/self-owned samples.

Tests pin explicit policy values, not environment-selected deployment settings.
The corpus is small and does not establish top-k safety for large populations,
false acceptance/rejection rates, demographic fairness, real model accuracy,
liveness, or a suitable production threshold. Use separately consented evaluation
data and the existing threshold-tuning workflow for accuracy calibration.

When intentionally changing distance math, serialization or matching policy,
review affected case expectations explicitly. Do not blindly regenerate expected
results or widen tolerances to make a changed decision pass. The 1e-7 distance
tolerance does not apply to boolean or refusal-reason assertions.

The file runs in the existing PostgreSQL 16/18 CI matrix. Local PostgreSQL checks
use the [isolated-schema harness](postgres-tests.md). Existing authentication,
enrollment and liveness known failures remain separate from these regressions.

Local focused results: **24 passed** on SQLite and **24 passed** on PostgreSQL
18. The remote PostgreSQL 16/18 workflow is configured, not locally verified.
