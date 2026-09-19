"""
FaceLogin -- application factory and entry point.

Run it in development with::

    python app.py

and in production with a real WSGI server::

    waitress-serve --listen=0.0.0.0:8000 wsgi:app

``app.py`` deliberately stays small: it wires extensions together, installs
error handling and logging, and registers the CLI.  All behaviour lives in
``routes/`` and ``services/``.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path

import click
from flask import Flask, current_app, jsonify, render_template, request
from flask_wtf.csrf import CSRFError, generate_csrf
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from config import BaseConfig, get_config
from extensions import csrf, db, limiter, login_manager, migrate
from utils.security import generate_csp_nonce, register_security_headers

logger = logging.getLogger("facelogin")


# ---------------------------------------------------------------------- #
# Factory                                                                #
# ---------------------------------------------------------------------- #
def create_app(config_name: str | None = None, overrides: dict | None = None) -> Flask:
    """Build and configure the Flask application.

    *overrides* is applied immediately after the configuration class and before
    any extension is initialised, so settings that extensions read at init time
    (``RATELIMIT_ENABLED``, ``WTF_CSRF_ENABLED``) can be changed by tests.
    """
    app = Flask(__name__, instance_relative_config=False)
    config_class = get_config(config_name)
    app.config.from_object(config_class)
    if overrides:
        app.config.update(overrides)

    _validate_secret_key(app)
    _configure_logging(app)
    _configure_sessions(app)
    _init_extensions(app)
    _register_blueprints(app)
    _register_error_handlers(app)
    _register_request_hooks(app)
    _register_cli(app)

    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    if app.config.get("TRUSTED_PROXY_COUNT", 0) > 0:
        count = int(app.config["TRUSTED_PROXY_COUNT"])
        app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            app.wsgi_app, x_for=count, x_proto=count, x_host=count, x_port=count
        )

    logger.info(
        "FaceLogin started | env=%s | debug=%s | db=%s | liveness=%s | threshold=%.2f",
        app.config["ENV_NAME"],
        app.debug,
        _safe_db_label(app.config["SQLALCHEMY_DATABASE_URI"]),
        app.config["LIVENESS_ENABLED"],
        app.config["FACE_DISTANCE_THRESHOLD"],
    )

    if app.config["FACE_EAGER_LOAD"] and not app.config["TESTING"]:
        _preload_face_model(app)

    return app


# ---------------------------------------------------------------------- #
# Wiring                                                                 #
# ---------------------------------------------------------------------- #
def _validate_secret_key(app: Flask) -> None:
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
        # In development, fall back to an ephemeral key but make it loud:
        # sessions will be invalidated on every restart.
        app.config["SECRET_KEY"] = os.urandom(32).hex()
        print("\n!! " + message.replace("\n", "\n!! ") + "\n", file=sys.stderr)


def _configure_sessions(app: Flask) -> None:
    """Translate the minutes-based config value into a timedelta."""
    from datetime import timedelta

    app.permanent_session_lifetime = timedelta(
        minutes=int(app.config["PERMANENT_SESSION_LIFETIME_MINUTES"])
    )


def _configure_logging(app: Flask) -> None:
    """Configure stdout logging and a rotating file on writable hosts.

    Passwords, hashes and embeddings are never passed to a logger anywhere in
    this codebase; the handlers below simply record what the app reports.
    """
    level = getattr(logging, str(app.config["LOG_LEVEL"]).upper(), logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S"
    )

    root = logging.getLogger()
    root.setLevel(level)
    # Rebuilding the app in tests must not stack handlers.
    for handler in list(root.handlers):
        if getattr(handler, "_facelogin", False):
            root.removeHandler(handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    console.setLevel(level)
    console._facelogin = True  # type: ignore[attr-defined]
    root.addHandler(console)

    # Vercel functions have a read-only application filesystem. Their logs are
    # collected from stdout, while long-running hosts can also keep a local
    # rotating file.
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

    # SQLAlchemy's own INFO chatter echoes SQL; keep it at WARNING.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    app.logger.setLevel(level)


def _enforce_sqlite_foreign_keys() -> None:
    """Turn on foreign-key enforcement for SQLite connections.

    PostgreSQL always enforces ``ON DELETE CASCADE``; SQLite ignores it unless
    the pragma is set per connection.  The test-suite runs on SQLite, so
    without this the cascade behaviour would be untested.
    """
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


_enforce_sqlite_foreign_keys()


def _init_extensions(app: Flask) -> None:
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    # Importing the package registers every model with db.metadata.
    import models  # noqa: F401
    from models.user import User

    @login_manager.user_loader
    def load_user(user_id: str):  # pragma: no cover - exercised via the client
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @login_manager.unauthorized_handler
    def unauthorized():
        """JSON for the API, a redirect for pages."""
        if _wants_json():
            return jsonify(
                {"success": False, "message": "Please sign in first.", "code": "unauthorized"}
            ), 401
        from flask import flash, redirect, url_for

        flash("Please sign in to continue.", "warning")
        return redirect(url_for("auth.login", next=request.path))

    register_security_headers(app)


def _register_blueprints(app: Flask) -> None:
    from routes.auth import bp as auth_bp
    from routes.dashboard import bp as dashboard_bp
    from routes.face import bp as face_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(face_bp)
    app.register_blueprint(dashboard_bp)


def _register_request_hooks(app: Flask) -> None:
    @app.before_request
    def _assign_csp_nonce() -> None:
        request.csp_nonce = generate_csp_nonce()  # type: ignore[attr-defined]

    @app.context_processor
    def _template_globals() -> dict:
        from datetime import datetime, timezone

        return {
            "app_name": "FaceLogin",
            "csrf_token": generate_csrf,
            "csp_nonce": getattr(request, "csp_nonce", ""),
            "current_year": datetime.now(timezone.utc).year,
            "liveness_enabled": bool(current_app.config["LIVENESS_ENABLED"]),
        }


def _wants_json() -> bool:
    """True when the caller is the AJAX layer rather than a browser page load."""
    if request.path.startswith("/api/"):
        return True
    if request.is_json:
        return True
    accept = request.accept_mimetypes
    return accept.best == "application/json" and not accept.accept_html


def _register_error_handlers(app: Flask) -> None:
    """User-friendly pages for humans, JSON for the API, tracebacks for nobody."""

    def respond(status: int, message: str, code: str, title: str, hint: str = ""):
        if _wants_json():
            body = {"success": False, "message": message, "code": code}
            return jsonify(body), status
        return render_template(
            "error.html", status=status, title=title, message=message, hint=hint
        ), status

    @app.errorhandler(400)
    def bad_request(_error):
        return respond(400, "That request could not be understood.", "bad_request", "Bad request")

    @app.errorhandler(401)
    def unauthorised(_error):
        return respond(401, "You need to sign in to see that page.", "unauthorized", "Sign in required")

    @app.errorhandler(403)
    def forbidden(_error):
        return respond(403, "You do not have access to that page.", "forbidden", "Not allowed")

    @app.errorhandler(404)
    def not_found(_error):
        return respond(
            404, "We could not find that page.", "not_found", "Page not found",
            "Check the address, or go back to your dashboard.",
        )

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return respond(405, "That action is not allowed here.", "method_not_allowed", "Not allowed")

    @app.errorhandler(413)
    def payload_too_large(_error):
        return respond(
            413, "That image is too large. Please try again.", "too_large", "Upload too large"
        )

    @app.errorhandler(429)
    def too_many_requests(_error):
        return respond(
            429,
            "Too many attempts. Please wait a minute and try again.",
            "rate_limited",
            "Slow down",
            "This limit protects every account from password-guessing attacks.",
        )

    @app.errorhandler(CSRFError)
    def csrf_error(error: CSRFError):
        logger.warning("CSRF failure on %s: %s", request.path, error.description)
        return respond(
            400,
            "Your session expired. Please reload the page and try again.",
            "csrf_error",
            "Session expired",
        )

    @app.errorhandler(SQLAlchemyError)
    def database_error(error: SQLAlchemyError):
        db.session.rollback()
        logger.exception("Database error on %s", request.path)
        return respond(
            503,
            "The database is unavailable right now. Please try again shortly.",
            "database_unavailable",
            "Service unavailable",
            "If this keeps happening, check that PostgreSQL is running.",
        )

    @app.errorhandler(Exception)
    def unexpected_error(error: Exception):
        # Let Werkzeug's own HTTP errors keep their status codes.
        if isinstance(error, HTTPException):
            return error
        db.session.rollback()
        logger.exception("Unhandled error on %s", request.path)
        if app.debug:
            raise error
        return respond(
            500,
            "Something went wrong on our side. The error has been logged.",
            "server_error",
            "Server error",
        )


def _preload_face_model(app: Flask) -> None:
    """Load InsightFace at start-up so the first sign-in is not slow.

    A failure here is reported but is not fatal: password sign-in, the
    dashboard and the history page must keep working even when the CV stack is
    broken or the model pack has not been downloaded yet.
    """
    from services.face_service import get_face_service

    try:
        get_face_service(app.config).load()
    except Exception as exc:  # pragma: no cover - environment dependent
        logger.error(
            "Face recognition is NOT available: %s\n"
            "Password sign-in still works. Fix the model, then restart.", exc,
        )


def _safe_db_label(uri: str) -> str:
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


# ---------------------------------------------------------------------- #
# CLI                                                                    #
# ---------------------------------------------------------------------- #
def _register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    @click.option("--drop", is_flag=True, help="DANGER: drop every table first.")
    def init_db(drop: bool) -> None:
        """Create the tables (safe: existing tables are left alone)."""
        if drop:
            click.confirm(
                "This deletes EVERY user, face and login record. Continue?", abort=True
            )
            db.drop_all()
            click.echo("Dropped all tables.")
        db.create_all()
        click.echo("Tables are ready.")

    @app.cli.command("db-check")
    def db_check() -> None:
        """Verify the database connection and report what is in it."""
        from models.face_data import FaceData
        from models.login_log import LoginLog
        from models.user import User

        try:
            db.session.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            click.secho(f"Cannot connect: {exc.__class__.__name__}", fg="red")
            click.echo("Check DATABASE_URL in .env, and that PostgreSQL is running.")
            raise SystemExit(1)

        click.secho("Database connection OK", fg="green")
        click.echo(f"  users      : {User.query.count()}")
        click.echo(f"  face_data  : {FaceData.query.filter_by(is_active=True).count()} active")
        click.echo(f"  login_logs : {LoginLog.query.count()}")

    @app.cli.command("create-user")
    @click.argument("username")
    @click.password_option()
    def create_user(username: str, password: str) -> None:
        """Create an account from the command line (no face data)."""
        from services import auth_service

        result = auth_service.register_user(username, password, password)
        if not result.ok:
            click.secho(result.message, fg="red")
            raise SystemExit(1)
        click.secho(f"Created user {username!r} (id={result.user.id}).", fg="green")

    @app.cli.command("list-users")
    def list_users() -> None:
        """List accounts and whether each has a face profile."""
        from models.user import User

        users = User.query.order_by(User.id).all()
        if not users:
            click.echo("No users yet.")
            return
        click.echo(f"{'id':>4}  {'username':<24} {'face':<6} {'active':<7} created")
        for user in users:
            click.echo(
                f"{user.id:>4}  {user.username:<24} "
                f"{('yes' if user.has_face else 'no'):<6} "
                f"{('yes' if user.is_active else 'no'):<7} "
                f"{user.created_at:%Y-%m-%d}"
            )

    @app.cli.command("face-reindex")
    def face_reindex() -> None:
        """Rebuild the in-memory face index from the database."""
        from services.face_index import get_index

        index = get_index()
        index.invalidate()
        click.secho(f"Face index rebuilt: {index.warm()} sample(s).", fg="green")

    @app.cli.command("purge-face-images")
    def purge_face_images() -> None:
        """Delete stored face crops past their retention period."""
        from services.identity_service import purge_expired_images

        removed = purge_expired_images()
        click.secho(f"Removed {removed} expired face crop(s).", fg="green")

    @app.cli.command("check-config")
    def check_config() -> None:
        """Print the effective configuration (secrets redacted)."""
        keys = [
            "ENV_NAME", "DEBUG", "FACE_DISTANCE_THRESHOLD", "FACE_MATCH_MARGIN",
            "MAX_FACE_SAMPLES", "MIN_FACE_SAMPLES", "INSIGHTFACE_MODEL",
            "INSIGHTFACE_PROVIDERS", "LIVENESS_ENABLED", "LIVENESS_CHALLENGE_COUNT",
            "SESSION_COOKIE_SECURE", "RATELIMIT_ENABLED", "STORE_FACE_IMAGES",
            "SECURITY_HEADERS_ENABLED", "TRUSTED_PROXY_COUNT",
        ]
        click.echo(f"{'DATABASE_URL':<28} {_safe_db_label(app.config['SQLALCHEMY_DATABASE_URI'])}")
        click.echo(f"{'SECRET_KEY':<28} {'set (' + str(len(app.config['SECRET_KEY'])) + ' chars)'}")
        for key in keys:
            click.echo(f"{key:<28} {app.config.get(key)}")


# ---------------------------------------------------------------------- #
# Entry point                                                            #
# ---------------------------------------------------------------------- #
if __name__ == "__main__":
    # Development server only. Production uses waitress/gunicorn -- see
    # README1.md, "Deployment".
    #
    # The application is built here rather than at module level so that
    # `import app` stays cheap for the test-suite and for the Flask CLI, which
    # discovers the create_app() factory on its own.
    app = create_app()
    host = os.environ.get("FLASK_RUN_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_RUN_PORT", "5000"))
    debug = bool(app.config.get("DEBUG")) and app.config["ENV_NAME"] != "production"
    print(f"\n  FaceLogin is running at  http://{host}:{port}\n  Press CTRL+C to stop.\n")
    app.run(host=host, port=port, debug=debug, use_reloader=debug)
