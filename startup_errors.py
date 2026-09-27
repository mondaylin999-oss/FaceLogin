"""Startup classifications based on exception types, never exception contents."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sys

REMEDIATION = {
    "configuration": "Review environment variables, secret configuration, numeric settings and listener port.",
    "database": "Check database availability, connection settings, permissions and required migrations.",
    "model": "Verify the model pack, ONNX runtime and model/provider configuration; password fallback may remain available.",
    "filesystem": "Check directory existence, permissions and free space for uploads, logs and model files.",
    "dependency": "Install the pinned requirements with the supported Python version and verify runtime dependencies.",
}


class StartupFailure(RuntimeError):
    def __init__(self, category):
        self.category = category if category in REMEDIATION else "dependency"
        self.code = "startup." + self.category
        self.remediation = REMEDIATION[self.category]
        super().__init__(f"{self.code}: {self.remediation}")


def classify_startup_failure(error, phase):
    if isinstance(error, StartupFailure):
        return error
    seen = set()
    current = error
    chain = []
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    if any(isinstance(item, (ImportError, ModuleNotFoundError)) for item in chain):
        category = "dependency"
    elif (
        any(
            any(
                base.__name__ == "SQLAlchemyError"
                and base.__module__.startswith("sqlalchemy")
                for base in type(item).__mro__
            )
            for item in chain
        )
        and phase != "configuration"
    ):
        category = "database"
    elif phase != "configuration" and any(isinstance(item, OSError) for item in chain):
        category = "filesystem"
    else:
        category = phase
    return StartupFailure(category)


def report_startup_failure(failure, *, fatal=True):
    # Logging may not exist yet or may itself have failed (e.g. log permissions).
    # Fixed fields only; no exception text, tracebacks, paths or config values.
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": "ERROR" if fatal else "WARNING",
        "event": (
            "application.startup_failed" if fatal else "application.startup_degraded"
        ),
        "code": failure.code,
        "category": failure.category,
        "fatal": fatal,
        "remediation": failure.remediation,
    }
    try:
        sys.stderr.write(json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stderr.flush()
    except OSError:
        pass  # A broken stderr must not replace the classified startup failure.
    return payload


@contextmanager
def startup_phase(category):
    try:
        yield
    except StartupFailure:
        raise
    except Exception as error:
        failure = classify_startup_failure(error, category)
        report_startup_failure(failure)
        raise failure from None


def startup_call(category, function, *args, **kwargs):
    with startup_phase(category):
        return function(*args, **kwargs)
