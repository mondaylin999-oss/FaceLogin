#!/usr/bin/env python
"""
FaceLogin -- environment self-check.

Runs through every prerequisite in order and prints one line per check, so a
broken install is obvious at a glance instead of appearing later as a stack
trace in the browser.

    python verify/verify_setup.py

Exit code 0 = everything essential passed.  Exit code 1 = something must be
fixed before the app will work.  Warnings (yellow "WARN") do not fail the run.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

PASS, FAIL, WARN = "PASS", "FAIL", "WARN"
_results: list[tuple[str, str, str]] = []


def record(status: str, title: str, detail: str = "") -> None:
    _results.append((status, title, detail))
    marker = {PASS: "[ OK ]", FAIL: "[FAIL]", WARN: "[WARN]"}[status]
    print(f"{marker}  {title}")
    if detail:
        for line in detail.strip().splitlines():
            print(f"         {line}")


def section(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


# ---------------------------------------------------------------------- #
def check_python() -> None:
    section("1. Python")
    version = sys.version_info
    label = f"Python {version.major}.{version.minor}.{version.micro}"
    if version < (3, 9):
        record(
            FAIL, label, "FaceLogin needs Python 3.9 or newer. Install 3.11 or 3.12."
        )
    elif version >= (3, 13):
        record(
            WARN,
            label,
            "insightface / onnxruntime wheels may not exist yet for 3.13. "
            "Use 3.11 or 3.12 if pip cannot find them.",
        )
    else:
        record(PASS, label)

    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if in_venv:
        record(PASS, "Running inside a virtual environment")
    else:
        record(
            WARN,
            "Not running inside a virtual environment",
            "Recommended:  python -m venv venv  then  venv\\Scripts\\activate",
        )


def check_packages() -> None:
    section("2. Python packages")
    required = [
        ("flask", "Flask"),
        ("flask_sqlalchemy", "Flask-SQLAlchemy"),
        ("flask_login", "Flask-Login"),
        ("flask_wtf", "Flask-WTF"),
        ("flask_limiter", "Flask-Limiter"),
        ("flask_migrate", "Flask-Migrate"),
        ("sqlalchemy", "SQLAlchemy"),
        ("psycopg2", "psycopg2-binary"),
        ("dotenv", "python-dotenv"),
        ("numpy", "numpy"),
    ]
    optional = [
        ("cv2", "opencv-python"),
        ("insightface", "insightface"),
        ("onnxruntime", "onnxruntime"),
    ]

    for module, package in required:
        try:
            importlib.import_module(module)
            record(PASS, package)
        except Exception as exc:
            record(FAIL, package, f"{exc}\nFix:  pip install -r requirements.txt")

    for module, package in optional:
        try:
            importlib.import_module(module)
            record(PASS, f"{package} (face recognition)")
        except Exception as exc:
            record(
                WARN,
                f"{package} is missing",
                f"{exc}\nPassword sign-in will still work; face sign-in will not.\n"
                "Fix:  pip install -r requirements-face.txt\n"
                "If that fails to build on Windows, see requirements-face.txt.",
            )


def check_env_file() -> None:
    section("3. Configuration (.env)")
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        record(
            FAIL,
            ".env is missing",
            "Fix (Windows):  copy .env.example .env\n"
            "Then edit it: set DATABASE_URL and SECRET_KEY.",
        )
        return
    record(PASS, ".env found")

    from config import get_config

    config = get_config(os.environ.get("FLASK_ENV", "development"))

    secret = config.SECRET_KEY or ""
    if (
        not secret
        or secret == "CHANGE_THIS_TO_A_LONG_RANDOM_SECRET"
        or len(secret) < 16
    ):
        record(
            FAIL,
            "SECRET_KEY is not set to a real value",
            'Generate one:  python -c "import secrets; print(secrets.token_hex(32))"\n'
            "Then put it in .env as SECRET_KEY=<value>",
        )
    else:
        record(PASS, f"SECRET_KEY is set ({len(secret)} characters)")

    uri = config.SQLALCHEMY_DATABASE_URI or ""
    if "YOUR_PASSWORD" in uri:
        record(
            FAIL,
            "DATABASE_URL still contains the placeholder password",
            "Edit .env and put your real PostgreSQL password in DATABASE_URL.",
        )
    elif not uri.startswith("postgresql"):
        record(
            WARN,
            f"DATABASE_URL is not PostgreSQL ({uri.split('://')[0]}://...)",
            "That is fine for experiments, but this project targets PostgreSQL.",
        )
    else:
        record(PASS, "DATABASE_URL is configured")

    if config.ENV_NAME == "production" and not config.SESSION_COOKIE_SECURE:
        record(
            FAIL,
            "Production without SESSION_COOKIE_SECURE",
            "Set SESSION_COOKIE_SECURE=true and serve the app over HTTPS.",
        )

    record(PASS, f"Face distance threshold: {config.FACE_DISTANCE_THRESHOLD}")
    record(
        PASS,
        f"Face samples per user:   {config.MAX_FACE_SAMPLES} "
        f"(minimum {config.MIN_FACE_SAMPLES})",
    )
    record(
        PASS, f"Liveness checks:         {'on' if config.LIVENESS_ENABLED else 'off'}"
    )


def check_database() -> None:
    section("4. Database")
    try:
        from sqlalchemy import inspect, text

        from app import create_app
        from extensions import db
    except Exception as exc:
        record(FAIL, "Could not import the application", str(exc))
        return

    try:
        app = create_app()
    except Exception as exc:
        record(FAIL, "The application could not start", str(exc))
        return

    with app.app_context():
        try:
            db.session.execute(text("SELECT 1"))
            record(PASS, "Connected to the database")
        except Exception as exc:
            record(
                FAIL,
                "Cannot connect to the database",
                f"{type(exc).__name__}: {str(exc).splitlines()[0]}\n"
                "Check that PostgreSQL is running, and that DATABASE_URL in .env is\n"
                "correct (user, password, host, port and database name).",
            )
            return

        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        for table in ("users", "face_data", "login_logs"):
            if table in tables:
                record(PASS, f"Table {table!r} exists")
            else:
                record(
                    FAIL,
                    f"Table {table!r} is missing",
                    "Fix: run database/schema.sql in pgAdmin 4 (or `flask init-db`).",
                )

        if "face_data" in tables:
            columns = {c["name"] for c in inspector.get_columns("face_data")}
            missing = {
                "face_encoding",
                "is_active",
                "updated_at",
                "embedding_dim",
            } - columns
            if missing:
                record(
                    FAIL,
                    "face_data is missing columns: " + ", ".join(sorted(missing)),
                    "Fix: run database/migrate_existing.sql in pgAdmin 4.",
                )
            else:
                record(PASS, "face_data has the expected columns")

        if "login_logs" in tables:
            columns = {c["name"] for c in inspector.get_columns("login_logs")}
            missing = {"success", "ip_address", "user_agent"} - columns
            if missing:
                record(
                    FAIL,
                    "login_logs is missing columns: " + ", ".join(sorted(missing)),
                    "Fix: run database/migrate_existing.sql in pgAdmin 4.",
                )
            else:
                record(PASS, "login_logs has the expected columns")

        if {"users", "face_data", "login_logs"} <= tables:
            from models.face_data import FaceData
            from models.login_log import LoginLog
            from models.user import User

            record(
                PASS,
                f"Rows: {User.query.count()} users, "
                f"{FaceData.query.filter_by(is_active=True).count()} active face samples, "
                f"{LoginLog.query.count()} log entries",
            )


def check_face_model() -> None:
    section("5. Face recognition model")

    packs_dir = PROJECT_ROOT / "insightface_model" / "models"
    packs = sorted(
        p.name for p in packs_dir.glob("*") if p.is_dir() and any(p.glob("*.onnx"))
    )
    if packs:
        record(
            PASS,
            "Model pack(s) in the project: " + ", ".join(packs),
            f"Loaded from {packs_dir} -- nothing is downloaded at sign-in time.",
        )
    else:
        record(
            WARN,
            "No model pack in insightface_model/models/",
            "InsightFace will download one (buffalo_l is 326 MB) during the first\n"
            "face sign-in. Fetch it now instead:\n"
            "  python verify/download_model.py buffalo_sc     (16 MB)\n"
            "  python verify/download_model.py buffalo_l      (326 MB)",
        )

    try:
        insightface = importlib.import_module("insightface")
    except Exception:
        record(
            WARN,
            "InsightFace is not installed -- skipping the model check",
            "Fix:  pip install -r requirements-face.txt",
        )
        return

    version = getattr(insightface, "__version__", "unknown")
    try:
        major = int(str(version).split(".")[0])
    except (TypeError, ValueError):
        major = -1
    if major >= 1:
        record(PASS, f"insightface {version} (pure-Python wheel, no compiler needed)")
    elif major == 0:
        record(
            WARN,
            f"insightface {version} is the old source-only release",
            "It needs a C++ compiler to install. Upgrade instead:\n"
            '  pip install --upgrade "insightface>=1.0.1"',
        )

    # Built without create_app() on purpose: a broken database must not hide
    # the answer to "is the face pipeline working?".
    try:
        import numpy as np

        from config import get_config
        from services.face_service import FaceService

        config_class = get_config(os.environ.get("FLASK_ENV", "development"))
        settings = {
            key: getattr(config_class, key)
            for key in dir(config_class)
            if key.isupper()
        }
        service = FaceService(settings)
        service.load()
        record(PASS, f"InsightFace model {settings['INSIGHTFACE_MODEL']!r} loaded")

        # A blank frame: no face is expected, and that is the correct answer.
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        if service.detect(blank):
            record(
                WARN,
                "The detector found a face in a blank image",
                "That is unusual; consider raising FACE_DET_SCORE_MIN.",
            )
        else:
            record(
                PASS, "The detector runs and correctly finds nothing in a blank frame"
            )
    except Exception as exc:
        record(
            WARN,
            "The face model could not be prepared",
            f"{type(exc).__name__}: {str(exc).splitlines()[0]}\n"
            "Fetch the pack once:  python verify/download_model.py buffalo_sc\n"
            "Password sign-in keeps working meanwhile; face endpoints return 503.",
        )


def check_folders() -> None:
    section("6. Folders and permissions")
    for name in ("uploads/faces", "logs"):
        path = PROJECT_ROOT / name
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            record(PASS, f"{name}/ exists and is writable")
        except Exception as exc:
            record(FAIL, f"{name}/ is not writable", str(exc))

    static_dir = PROJECT_ROOT / "static"
    if (static_dir / "faces").exists():
        record(
            FAIL,
            "Face images are inside static/",
            "Biometric images must never be web-servable. Move them to uploads/faces/.",
        )
    else:
        record(PASS, "No biometric data inside static/")

    gitignore = PROJECT_ROOT / ".gitignore"
    if gitignore.is_file() and ".env" in gitignore.read_text(encoding="utf-8"):
        record(PASS, ".env is listed in .gitignore")
    else:
        record(
            FAIL,
            ".env is NOT ignored by git",
            "Add '.env' to .gitignore before committing.",
        )


# ---------------------------------------------------------------------- #
def main() -> int:
    print("=" * 72)
    print("  FaceLogin -- environment self-check")
    print("=" * 72)

    check_python()
    check_packages()
    check_env_file()
    check_database()
    check_face_model()
    check_folders()

    failures = [r for r in _results if r[0] == FAIL]
    warnings = [r for r in _results if r[0] == WARN]

    print()
    print("=" * 72)
    print(
        f"  {len(_results) - len(failures) - len(warnings)} passed, "
        f"{len(warnings)} warning(s), {len(failures)} failure(s)"
    )
    print("=" * 72)

    if failures:
        print("\nFix these before starting the app:")
        for _, title, _detail in failures:
            print(f"  - {title}")
        return 1

    print("\nEverything essential is in place. Start the app with:  python app.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
