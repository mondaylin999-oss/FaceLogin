import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from flask import g, has_request_context, request, session


_SENSITIVE_VALUE = re.compile(
    r"\b(user_id|password|token|secret|authorization)=([^\s,)]+)", re.IGNORECASE
)


def ensure_request_log_context() -> None:
    """Initialize correlation fields even if an extension rejects a request early."""
    if not has_request_context():
        return
    if not hasattr(g, "request_id"):
        g.request_id = uuid4().hex
        g.request_started_at = time.perf_counter()


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line, with bounded request context and no raw user ID."""

    def __init__(self, *, secret_key: str, deployment: str) -> None:
        super().__init__()
        self._secret_key = str(secret_key).encode("utf-8")
        self._deployment = deployment

    def format(self, record: logging.LogRecord) -> str:
        request_id = route = user_identifier = latency_ms = None
        user_id = getattr(record, "audit_user_id", None)
        if has_request_context():
            ensure_request_log_context()
            request_id = getattr(g, "request_id", None)
            route = request.url_rule.rule if request.url_rule else None
            started_at = getattr(g, "request_started_at", None)
            if started_at is not None:
                latency_ms = round((time.perf_counter() - started_at) * 1000, 2)
            if user_id is None:
                user_id = session.get("_user_id")
        if user_id is not None:
            digest = hmac.new(
                self._secret_key, str(user_id).encode("utf-8"), hashlib.sha256
            ).hexdigest()
            user_identifier = f"u_{digest[:16]}"

        message = _SENSITIVE_VALUE.sub(lambda match: f"{match.group(1)}=[redacted]", record.getMessage())
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "event": getattr(record, "event", "application.log"),
            "request_id": request_id,
            "route": route,
            "latency_ms": latency_ms,
            "deployment": self._deployment,
            "user_identifier": user_identifier,
            "logger": record.name,
            "message": message,
        }
        for key in ("method", "status_code", "error_type"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info and "error_type" not in payload:
            payload["error_type"] = record.exc_info[0].__name__
        if record.exc_info and record.exc_info[2]:
            payload["stack"] = [
                {"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
                for frame in traceback.extract_tb(record.exc_info[2])
            ]
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(app) -> None:
    """Configure JSON-line stdout logging and a rotating file on writable hosts."""
    level = getattr(logging, str(app.config["LOG_LEVEL"]).upper(), logging.INFO)
    fmt = JsonLogFormatter(
        secret_key=app.secret_key,
        deployment=app.extensions["facelogin.runtime"].capabilities.platform,
    )

    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        if getattr(handler, "_facelogin", False):
            root.removeHandler(handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    console.setLevel(level)
    console._facelogin = True  # type: ignore[attr-defined]
    root.addHandler(console)

    if not app.config["TESTING"] and not os.environ.get("VERCEL"):
        log_dir = Path(app.config["LOG_DIR"])
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_dir / "facelogin.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        file_handler.setLevel(level)
        file_handler._facelogin = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)

    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    app.logger.setLevel(level)


def enforce_sqlite_foreign_keys() -> None:
    """Turn on foreign-key enforcement for SQLite connections."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    @event.listens_for(Engine, "connect")
    def _set_pragma(dbapi_connection, _record):  # pragma: no cover - driver hook
        module = type(dbapi_connection).__module__
        if "sqlite" not in module:
            return
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


enforce_sqlite_foreign_keys()
