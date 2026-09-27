import os
import re
import sys
from datetime import timedelta
from urllib.parse import urlparse
from flask import Flask


def _parse_rate_limit(value: str) -> tuple[int, str]:
    """Return (count, unit) for a Flask-Limiter rate string such as '10 per minute'."""
    match = re.fullmatch(
        r"\s*(\d+)\s+per\s+(second|minute|hour|day)\s*(?:;\s*\d+\s+per\s+(second|minute|hour|day))?\s*",
        (value or "").strip(),
        re.IGNORECASE,
    )
    if match is None:
        raise ValueError(f"Invalid rate limit: {value!r}")
    count = int(match.group(1))
    unit = match.group(2).lower()
    if count <= 0:
        raise ValueError(f"Rate limit count must be positive: {value!r}")
    if unit not in {"second", "minute", "hour", "day"}:
        raise ValueError(f"Unsupported rate-limit unit: {value!r}")
    return count, unit


def validate_secret_key(app: Flask) -> None:
    """Refuse to start with a missing or placeholder SECRET_KEY."""
    key = app.config.get("SECRET_KEY") or ""
    placeholder = key.strip() in {
        "",
        "CHANGE_THIS_TO_A_LONG_RANDOM_SECRET",
        "changeme",
        "secret",
    }

    if app.config["TESTING"]:
        return

    if placeholder or len(key) < 16:
        message = (
            "SECRET_KEY is missing or is still the placeholder value.\n"
            '  1. Generate one:  python -c "import secrets; print(secrets.token_hex(32))"\n'
            "  2. Put it in .env as  SECRET_KEY=<the value you just generated>\n"
            "Sessions and CSRF tokens are signed with this key, so the app will "
            "not start without a real one."
        )
        if app.config["ENV_NAME"] == "production":
            raise RuntimeError(message)
        app.config["SECRET_KEY"] = os.urandom(32).hex()
        print("\n!! " + message.replace("\n", "\n!! ") + "\n", file=sys.stderr)


def validate_app_config(app: Flask) -> None:
    """Validate startup configuration values that must be valid before a production app starts."""
    config = app.config
    if config.get("TESTING"):
        return

    issues: list[str] = []

    database_uri = str(config.get("SQLALCHEMY_DATABASE_URI") or "").strip()
    if not database_uri:
        issues.append("DATABASE_URL is not configured.")
    else:
        parsed = urlparse(database_uri)
        if parsed.scheme not in {
            "postgresql",
            "postgresql+psycopg2",
            "postgresql+pg8000",
            "sqlite",
        }:
            issues.append(
                "DATABASE_URL must be a valid database URI (PostgreSQL or SQLite for tests)."
            )

    if config.get("ENV_NAME") == "production":
        if not bool(config.get("SESSION_COOKIE_SECURE")):
            issues.append(
                "SESSION_COOKIE_SECURE must be True when ENV_NAME='production'."
            )
        if config.get("PREFERRED_URL_SCHEME", "http") not in {"http", "https"}:
            issues.append("PREFERRED_URL_SCHEME must be 'http' or 'https'.")

    proxy_count = int(config.get("TRUSTED_PROXY_COUNT", 0) or 0)
    if proxy_count < 0:
        issues.append("TRUSTED_PROXY_COUNT must be >= 0.")

    for value_name, value in (
        ("FACE_DISTANCE_THRESHOLD", config.get("FACE_DISTANCE_THRESHOLD", 0.5)),
        ("FACE_MATCH_MARGIN", config.get("FACE_MATCH_MARGIN", 0.05)),
        ("LIVENESS_YAW_THRESHOLD", config.get("LIVENESS_YAW_THRESHOLD", 16.0)),
        ("LIVENESS_CENTER_YAW_MAX", config.get("LIVENESS_CENTER_YAW_MAX", 10.0)),
    ):
        try:
            number = float(value)
        except (TypeError, ValueError):
            issues.append(f"{value_name} must be numeric.")
            continue
        if value_name in {"FACE_DISTANCE_THRESHOLD", "FACE_MATCH_MARGIN"}:
            if not (0.0 <= number <= 2.0):
                issues.append(f"{value_name} must be between 0.0 and 2.0.")
        elif value_name in {"LIVENESS_YAW_THRESHOLD", "LIVENESS_CENTER_YAW_MAX"}:
            if number < 0.0:
                issues.append(f"{value_name} must be >= 0.0.")

    min_samples = int(config.get("MIN_FACE_SAMPLES", 1) or 0)
    max_samples = int(config.get("MAX_FACE_SAMPLES", 5) or 0)
    if min_samples < 1 or max_samples < min_samples:
        issues.append(
            "MIN_FACE_SAMPLES and MAX_FACE_SAMPLES must satisfy 1 <= MIN <= MAX."
        )

    for field in ("RATELIMIT_LOGIN", "RATELIMIT_FACE_LOGIN", "RATELIMIT_REGISTER"):
        try:
            _parse_rate_limit(str(config.get(field, "")))
        except ValueError as exc:
            issues.append(f"{field} is invalid: {exc}")

    for field, default in (
        ("LOGIN_LOCKOUT_THRESHOLD", 5),
        ("LOGIN_LOCKOUT_SECONDS", 300),
        ("LOGIN_LOCKOUT_MAX_SECONDS", 3600),
    ):
        try:
            value = int(config.get(field, default) or 0)
        except (TypeError, ValueError):
            issues.append(f"{field} must be an integer.")
            continue
        if value < 0:
            issues.append(f"{field} must be >= 0.")
        if field == "LOGIN_LOCKOUT_THRESHOLD" and value == 0:
            continue
        if (
            field in {"LOGIN_LOCKOUT_SECONDS", "LOGIN_LOCKOUT_MAX_SECONDS"}
            and value <= 0
        ):
            issues.append(f"{field} must be > 0 when enabled.")

    model_root = str(config.get("INSIGHTFACE_ROOT") or "").strip()
    from services.incident_service import incident_safe_mode

    if model_root and not incident_safe_mode(config) and not os.path.isdir(model_root):
        issues.append(f"INSIGHTFACE_ROOT does not exist: {model_root}")

    if issues:
        raise ValueError("; ".join(issues))

    return None


def configure_sessions(app: Flask) -> None:
    """Translate the minutes-based config value into a timedelta."""
    app.permanent_session_lifetime = timedelta(
        minutes=max(1, int(app.config["PERMANENT_SESSION_LIFETIME_MINUTES"]))
    )


def safe_db_label(uri: str) -> str:
    """A connection description with the password removed, safe to log."""
    try:
        if "://" not in uri:
            return uri
        scheme, rest = uri.split("://", 1)
        if "@" in rest:
            credentials, host = rest.rsplit("@", 1)
            user = credentials.split(":", 1)[0]
            return f"{scheme}://{user}:***@{host}"
        return uri
    except Exception:  # pragma: no cover - never break start-up over a log line
        return "<database>"
