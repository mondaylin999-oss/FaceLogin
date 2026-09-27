# Image fuzz testing (task 130)

Install `requirements-dev.txt`, then run:

```text
python -m pytest tests/test_image_fuzz.py --tb=short
```

Tests exercise real OpenCV decoding and both `/api/face/login` and authenticated
`/api/face/register`. Only the detector is substituted: valid images must reach
it; invalid images must not. No camera, model download, external service, real
image or biometric sample is used.

## Corpus and assertions

- Generated invalid-signature binary blobs and Unicode/base64 strings, bounded
  to 4096 bytes/characters; PNG body bit flips preserve small dimensions.
- Truncated JPEG/PNG/WebP, malformed JSON, wrong-type image fields, and both
  supported `image` and `frame` request fields.
- Synthetic high-frequency grayscale, RGB, RGBA and 16-bit PNGs. OpenCV's
  `IMREAD_COLOR` normalizes them to three-channel, 8-bit BGR before detection.
- Exact 120-pixel minimum-resolution boundary, data-URL wrappers, active-content,
  archive/pickle-like nonimages, and trailing-script bytes.
- Real 6 MiB decoded-byte cap and corresponding base64 ceiling. The native decoder
  is replaced only at the exact byte boundary to prove rejection precedes its
  invocation. HTTP tests exercise real size rejection: oversized requests are
  413; requests within their cap but above the frame cap are 400. HTTP limits are
  lowered/raised only in those isolated test fixtures.
- Safe rejection means controlled `bad_image`, no face rows, no successful face
  login audit, and no newly authenticated login. Enrollment authentication is
  preserved. Positive controls reach the detector and receive `no_face`.

Pure generated checks use at most 60 examples; HTTP checks use 24. Generation is
repeatable for fixed Python/Hypothesis/test versions. Nested generated functions
avoid disabling fixture health checks. HTTP examples retain one synthetic
account where required, with fresh application contexts to avoid cached-user
leakage. Repeated rejected input must never accumulate face rows or sessions.

## Limits

Truncated/mutated files can remain decodable, particularly JPEG. Such inputs must
produce a correctly shaped picture or a controlled error, not be rejected just
because bytes changed. Valid containers can have trailing content; pixel decoding
does not prove strict container/MIME validation or adversarial-face accuracy.

This bounded corpus does not exhaust native codecs, prove decompression-bomb
resistance, impose a production pixel ceiling, or sandbox native crashes. PNG
mutations preserve small dimensions; gigantic declared dimensions are deliberately
not sent to native decoding. The compressed-byte cap is not a decoded-memory
limit. Isolated native fuzzing and resource-limit hardening remain separate work.

This file runs in the existing PostgreSQL 16/18 CI matrix; local verification uses
the [isolated-schema harness](postgres-tests.md). Existing
[authentication failures](auth-property-tests.md) and
[enrollment races](concurrent-enrollment.md) are not fixed by task 130.

Local focused results: **38 passed** on SQLite and **38 passed** on PostgreSQL
18. The configured CI PostgreSQL 16/18 matrix still needs its remote run.
