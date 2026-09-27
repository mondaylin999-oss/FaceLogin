"""Operator diagnostics with fixed messages, never raw configuration or errors."""

from pathlib import Path
from types import SimpleNamespace
import tempfile

from sqlalchemy import inspect, text

from extensions import db
from services.health_service import _database_ready, _model_ready


def can_view_diagnostics(user, config):
    allowed = {
        value.strip()
        for value in str(config.get("DIAGNOSTICS_USER_IDS", "")).split(",")
        if value.strip().isdigit()
    }
    return bool(
        user.is_authenticated and user.is_active and str(user.get_id()) in allowed
    )


def _database_connection(app):
    with db.engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return True


def _model_files(app):
    from services.face_service import get_face_service

    service = get_face_service(app.config)
    if not hasattr(service, "_resolve_model_root"):
        return None
    root = service._resolve_model_root()
    root = (
        Path(root)
        if root
        else Path(app.config.get("INSIGHTFACE_HOME") or Path.home() / ".insightface")
    )
    folder = root / "models" / str(app.config.get("INSIGHTFACE_MODEL", "buffalo_l"))
    # Presence/readability only; validity is separately reported by runtime status.
    paths = list(folder.glob("*.onnx"))
    if not paths:
        return False
    for path in paths:
        with path.open("rb") as model:
            if not model.read(1):
                return False
    return True


def _storage(app):
    with tempfile.TemporaryFile(dir=app.config["UPLOAD_FOLDER"]) as probe:
        probe.write(b"diagnostics")
        probe.flush()
        probe.seek(0)
        return probe.read() == b"diagnostics"


def _migrations(app):
    expected = {
        p.name.split("_", 1)[0]
        for p in (Path(app.root_path) / "supabase" / "migrations").glob("*.sql")
    }
    if not expected:
        return None
    with db.engine.connect() as connection:
        if connection.dialect.name != "postgresql":
            return None
        if not inspect(connection).has_table(
            "schema_migrations", schema="supabase_migrations"
        ):
            return None
        applied = {
            str(row[0])
            for row in connection.execute(
                text("SELECT version FROM supabase_migrations.schema_migrations")
            )
        }
    return expected.issubset(applied)


def _configuration(app):
    from app_factory.configuration import validate_app_config

    # Reuse startup checks, but never display their potentially sensitive errors.
    validate_app_config(SimpleNamespace(config={**app.config, "TESTING": False}))
    key = app.config.get("SECRET_KEY") or ""
    if not app.testing and (
        len(key) < 16
        or str(key).strip()
        in {"secret", "changeme", "CHANGE_THIS_TO_A_LONG_RANDOM_SECRET"}
    ):
        return False
    return not (app.config.get("ENV_NAME") == "production" and app.debug)


def dependency_diagnostics(app):
    """Each check is isolated so one unavailable dependency cannot hide the rest."""
    specs = (
        (
            "Database connectivity",
            _database_connection,
            "Connection and SELECT probe passed.",
            "Check the database service, connection settings and network access.",
        ),
        (
            "Database schema",
            _database_ready,
            "Required tables and columns are accessible.",
            "Apply the repository database migrations and verify SELECT permissions.",
        ),
        (
            "Model files",
            _model_files,
            "At least one nonempty ONNX file is readable; runtime validity is checked separately.",
            "Install the required model pack and verify file permissions.",
        ),
        (
            "Model readiness",
            _model_ready,
            "The face engine reports loaded in this process.",
            "Review server logs and model dependencies; this page never loads models.",
        ),
        (
            "Storage",
            _storage,
            "Temporary write/read probe passed and was removed.",
            "Check upload-directory permissions and available disk space.",
        ),
        (
            "Migrations",
            _migrations,
            "All repository Supabase migration versions are recorded as applied.",
            "Apply pending Supabase migrations; do not change the ledger manually.",
        ),
        (
            "Configuration",
            _configuration,
            "Startup configuration checks passed.",
            "Review deployment settings using the configuration documentation.",
        ),
    )
    results = []
    for name, check, passed, failed in specs:
        try:
            outcome = check(app)
            state = "unknown" if outcome is None else "passed" if outcome else "failed"
        except Exception:
            state = "failed"
        message = passed if state == "passed" else failed
        if state == "unknown":
            message = (
                "No supported migration ledger is available; schema compatibility is reported separately."
                if name == "Migrations"
                else "This injected model service does not expose local file diagnostics."
            )
        results.append({"name": name, "state": state, "message": message})
    return results
