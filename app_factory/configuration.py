import os
import sys
from datetime import timedelta


def validate_secret_key(app) -> None:
    """Refuse to start with a missing or placeholder SECRET_KEY."""
    key = app.config.get("SECRET_KEY") or ""
    placeholder = key.strip() in {"", "CHANGE_THIS_TO_A_LONG_RANDOM_SECRET", "changeme", "secret"}

    if app.config["TESTING"]:
        return

    if placeholder or len(key) < 16:
        message = (
            "SECRET_KEY is missing or is still the placeholder value.\n"
            "  1. Generate one:  python -c \"import secrets; print(secrets.token_hex(32))\"\n"
            "  2. Put it in .env as  SECRET_KEY=<the value you just generated>\n"
            "Sessions and CSRF tokens are signed with this key, so the app will "
            "not start without a real one."
        )
        if app.config["ENV_NAME"] == "production":
            raise RuntimeError(message)
        app.config["SECRET_KEY"] = os.urandom(32).hex()
        print("\n!! " + message.replace("\n", "\n!! ") + "\n", file=sys.stderr)


def configure_sessions(app) -> None:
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
