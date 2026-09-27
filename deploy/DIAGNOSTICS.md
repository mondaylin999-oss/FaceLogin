# Operator diagnostics (task 116)

`GET /diagnostics` requires a valid signed-in database session and an active
account whose numeric ID is in the server-side `DIAGNOSTICS_USER_IDS`
comma-separated allowlist. Blank (the default) denies all accounts. Configure
only trusted operator accounts, then sign in normally; no shared bearer token
or new administrator role is introduced. Operators see a Diagnostics navigation
link. Anonymous visitors are sent to login; other accounts receive HTTP 403.
An account cannot grant itself access by changing profile or request parameters.

Checks cover database connectivity, required schema, readable nonempty ONNX
files, runtime model readiness, temporary storage writes, Supabase migration
history, and startup configuration validation. Each failure is isolated and
shown with a fixed remediation message. No raw exception, secret/config dump,
connection URL, filesystem path, account data or biometric payload is displayed.
Responses prohibit caching and indexing. Every reload repeats checks; it never
loads/downloads models, executes migrations, or modifies application data.

Model file presence does not prove that a model is valid or loaded. Injected
model services without file diagnostics show unknown. Runtime state belongs to
the current process. Storage writes only a temporary probe that is removed.
Configuration validation checks startup rules, not every conceivable deployment
setting. Test configuration permits its test secret, but other rules are checked.

Migration status compares repository SQL migration versions against
`supabase_migrations.schema_migrations` on PostgreSQL. Missing ledger, SQLite,
or missing packaged migration files report unknown, not success. Insufficient
ledger access reports failed. Manually applied SQL can yield a compatible schema
while migration history remains unknown; do not fabricate ledger entries.

Database-backed authentication must succeed before diagnostics can be viewed.
A total database outage may prevent accessing this page; use the public generic
readiness endpoint and hosting logs instead. This page is not an authentication
bypass or a replacement for out-of-band monitoring. Keep backend connection
timeouts and probe frequency appropriate for the deployment.
