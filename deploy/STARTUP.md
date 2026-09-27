# Startup failure classification (task 118)

Startup phases emit fixed JSON events to stderr with timestamp, level, event,
code, category, fatal flag and remediation. This works before application
logging is configured or when log-file creation fails. Raw exception messages,
tracebacks, connection strings, credentials and paths are not emitted. Raised
`StartupFailure` errors suppress chained raw tracebacks. The classifier uses
exception types/causes and phase context, not string matching on error messages.

Codes and actions:

- `startup.configuration`: review environment, secret, numeric and listener settings.
- `startup.database`: check service/network availability, credentials, SELECT
  permissions, and schema migrations.
- `startup.filesystem`: check directory permissions, existence and disk capacity.
- `startup.dependency`: install requirements for the supported Python version;
  check native libraries and the optional face stack.
- `startup.model`: verify model pack, runtime providers and model configuration.

Fatal events use `application.startup_failed` and abort startup. Model eager-load
failures instead emit `application.startup_degraded` with `fatal=false`, preserving
password fallback. Wrapped import errors classify as dependency failures even
when encountered during model loading. Model-related filesystem errors classify
as filesystem failures. Readiness policy still controls whether a degraded face
engine permits traffic (see HEALTH.md).

The managed `python serve.py` launcher verifies database connectivity and required
tables/columns before binding its listening socket. Apply migrations before
starting it. The application factory does not run this connectivity preflight,
so database migration/repair CLI commands can still construct the app. Other
WSGI entry points rely on readiness for runtime dependency checks.

The standard-library-only reporter is imported before launcher dependencies, so
missing Waitress/framework packages can be classified. A broken Python runtime,
errors before the reporter can be imported, syntax errors in the reporter, or
unwritable stderr cannot reliably emit a classification. Fixed remediation is
intentionally broad: inspect the deployment configuration privately for details,
not public health endpoints. No secrets are persisted by this reporter.
