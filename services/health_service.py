from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

import models  # noqa: F401 -- registers the required tables with SQLAlchemy
from extensions import db


@dataclass(frozen=True)
class HealthStatus:
    """Readiness flags for the application and its backing services."""

    app: bool
    database: bool
    model: bool
    storage: bool

    @property
    def ok(self) -> bool:
        return self.app and self.database and self.model and self.storage

    def to_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "database": self.database,
            "model": self.model,
            "storage": self.storage,
            "ok": self.ok,
        }


def _database_ready(app) -> bool:
    if app is None:
        return False
    if not getattr(app, "config", None):
        return False
    required_tables = tuple(db.metadata.tables.values())
    if not required_tables:
        return False

    try:
        with app.app_context(), db.engine.connect() as connection:
            for table in required_tables:
                # LIMIT 0 verifies the connection, table, columns, and SELECT
                # permission without reading any account or biometric rows.
                connection.execute(select(*table.columns).limit(0))
    except (SQLAlchemyError, RuntimeError) as error:
        from services.metrics import record_database_failure

        record_database_failure(error)
        return False
    return True


def _model_ready(app) -> bool:
    if app is None:
        return False
    config = getattr(app, "config", None)
    if config is None:
        return False

    from services.face_service import get_face_service

    try:
        return bool(get_face_service(config).is_loaded)
    except Exception:
        return False


def _storage_ready(app) -> bool:
    if app is None:
        return False
    config = getattr(app, "config", None)
    if config is None:
        return False

    upload_dir = str(config.get("UPLOAD_FOLDER") or "").strip()
    if not upload_dir:
        return False

    path = Path(upload_dir)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return path.exists() and path.is_dir() and os.access(path, os.W_OK)


def get_health_status(app) -> HealthStatus:
    """Return the runtime readiness for the app, database, model, and storage."""
    app_ok = app is not None and getattr(app, "config", None) is not None
    database_ok = _database_ready(app)
    model_ok = _model_ready(app)
    storage_ok = _storage_ready(app)
    return HealthStatus(
        app=app_ok,
        database=database_ok,
        model=model_ok,
        storage=storage_ok,
    )


def is_application_ready(app) -> bool:
    """Check required dependencies without loading models or exposing details."""
    try:
        controller = app.extensions.get("facelogin.shutdown")
        if controller is not None and controller.draining:
            return False
        if not _database_ready(app):
            return False
        if app.config.get("RATELIMIT_ENABLED", True):
            from extensions import limiter

            if not limiter.storage.check():
                return False
        from services.incident_service import incident_safe_mode

        if (
            app.config.get("READINESS_REQUIRE_FACE_MODEL", True)
            and not incident_safe_mode(app.config)
            and not _model_ready(app)
        ):
            return False
        if app.config.get("STORE_FACE_IMAGES", False):
            path = Path(app.config["UPLOAD_FOLDER"])
            # Probe actual writes, not just permissions; removes only this probe.
            with tempfile.TemporaryFile(dir=path) as probe:
                probe.write(b"readiness")
                probe.flush()
                probe.seek(0)
                if probe.read() != b"readiness":
                    return False
        return True
    except Exception:
        # Driver, backend and filesystem messages can contain credentials.
        # Readiness never echoes them or enables exception/debug output.
        return False
