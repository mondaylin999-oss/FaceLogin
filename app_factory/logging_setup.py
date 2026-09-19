import logging
import logging.handlers
import os
import sys
from pathlib import Path


def configure_logging(app) -> None:
    """Configure stdout logging and a rotating file on writable hosts."""
    level = getattr(logging, str(app.config["LOG_LEVEL"]).upper(), logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S"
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
