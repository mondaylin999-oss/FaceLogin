# Liveness and readiness (task 115)

`GET /api/live` returns HTTP 200 and `{"status":"alive"}` when this WSGI
process can answer. It performs no database, model, filesystem, rate-limit
storage, or user-session validation. Use it for process-restart checks, not
as proof the application can serve authentication traffic.

`GET /api/ready` returns HTTP 200 with `{"status":"ready"}` only when required
dependencies pass; otherwise HTTP 503 with `{"status":"not_ready"}`. It checks:

- Database connection and SELECT access to all registered tables/columns,
  including session and security-event schema, without reading user rows.
- Rate-limiter backend health if rate limiting is enabled.
- An actually loaded face engine when `READINESS_REQUIRE_FACE_MODEL=true`
  (the default outside tests). A directory alone is not sufficient. Probes
  never load/download models. Use eager loading for model-required deployments;
  lazy loading cannot become ready until another operation loads the engine.
- Actual temporary write/read access in `UPLOAD_FOLDER` when
  `STORE_FACE_IMAGES=true`. Only the probe's own temporary file is removed.
  Storage is optional when images are not retained.

Set `READINESS_REQUIRE_FACE_MODEL=false` only when password/passkey availability
is sufficient to accept traffic even with an unavailable face engine. This
setting changes readiness policy; it does not disable face routes. Testing
configuration uses this policy because tests normally do not load real models.
Incident-safe mode overrides the model requirement while disabling face login;
see [INCIDENT-SAFE-MODE.md](INCIDENT-SAFE-MODE.md).

Both endpoints are unauthenticated, exempt from rate limiting, return only
generic state, and send `Cache-Control: no-store`. They skip loading or touching
the account referenced by a cookie, so stale cookies cannot turn an outage into
a probe exception. Dependency names, versions, paths, exceptions and credentials
are not returned. The existing `/api/health` is a readiness alias; its previous
detailed JSON flags have been removed. Update consumers that inspect those flags.
Render now uses `/api/ready` for its deployment health check.

Readiness is an instantaneous check, not a guarantee of future availability or
an inference smoke test. It does not run migrations or inspect biometric rows.
Configure database connection/pool and remote limiter timeouts appropriately
for your host's probe timeout. For example, use PostgreSQL connection timeout
and SQLAlchemy pool settings; these probes do not impose a universal network
deadline. Avoid very frequent readiness polling because it queries the schema.
