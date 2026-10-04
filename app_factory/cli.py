import click
import logging
import json
from flask import Flask
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app_factory.configuration import safe_db_label


def register_cli(app: Flask) -> None:
    @app.cli.command("evaluate-alerts")
    def evaluate_alerts_command() -> None:
        """Evaluate collected aggregate JSON from stdin; no notifications sent."""
        from services.alert_service import evaluate_alerts

        try:
            payload = click.get_text_stream("stdin").read(1_000_001)
            if len(payload) > 1_000_000:
                raise ValueError("Oversized input")
            results = evaluate_alerts(json.loads(payload))
        except (ValueError, TypeError):
            click.echo("Invalid or oversized aggregate alert input.", err=True)
            raise SystemExit(2) from None
        click.echo(json.dumps(results, separators=(",", ":")))
        if any(item["state"] == "firing" for item in results):
            raise SystemExit(1)
        if any(item["state"] == "unknown" for item in results):
            raise SystemExit(2)

    @app.cli.command("init-db")
    @click.option("--drop", is_flag=True, help="DANGER: drop every table first.")
    def init_db(drop: bool) -> None:
        """Create the tables (safe: existing tables are left alone)."""
        from extensions import db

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
        from extensions import db

        try:
            db.session.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            click.secho(f"Cannot connect: {exc.__class__.__name__}", fg="red")
            click.echo("Check DATABASE_URL in .env, and that PostgreSQL is running.")
            raise SystemExit(1)

        click.secho("Database connection OK", fg="green")
        click.echo(f"  users      : {User.query.count()}")
        click.echo(
            f"  face_data  : {FaceData.query.filter_by(is_active=True).count()} active"
        )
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
                f"{'yes' if user.has_face else 'no':<6} "
                f"{'yes' if user.is_active else 'no':<7} "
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

        try:
            removed = purge_expired_images()
        except Exception:
            logging.getLogger("facelogin.cleanup").error(
                "Face-image cleanup failed",
                extra={"event": "cleanup.face_images.failed"},
            )
            from extensions import db

            try:
                db.session.rollback()
            finally:
                raise click.ClickException(
                    "Face-image cleanup failed. Check database and storage availability; review server logs."
                ) from None
        logging.getLogger("facelogin.cleanup").info(
            "Face-image cleanup completed",
            extra={"event": "cleanup.face_images.completed"},
        )
        click.secho(f"Removed {removed} expired face crop(s).", fg="green")

    @app.cli.command("purge-school-face-data")
    @click.option(
        "--apply", is_flag=True, help="Delete expired school-linked face samples."
    )
    def purge_school_face_data(apply: bool) -> None:
        """Dry-run by default; schedule --apply after policy approval."""
        from services.school_retention_service import (
            expired_school_face_user_ids,
            purge_expired_school_faces,
        )

        if not app.config["SCHOOL_SAFEGUARDS_ENABLED"]:
            raise click.ClickException("Apply the safeguards migration before cleanup.")
        try:
            if not apply:
                count = len(expired_school_face_user_ids())
                click.echo(
                    f"Dry run: {count} school-linked account(s) eligible. No data deleted."
                )
                return
            count, removed = purge_expired_school_faces()
        except ValueError as error:
            raise click.ClickException(str(error)) from None
        except Exception:
            logging.getLogger("facelogin.cleanup").exception(
                "School face cleanup failed"
            )
            raise click.ClickException(
                "School face cleanup failed; inspect server logs."
            ) from None
        click.echo(
            f"Deleted {removed} face sample(s) from {count} school-linked account(s)."
        )

    @app.cli.command("check-config")
    def check_config() -> None:
        """Print the effective configuration (secrets redacted)."""
        keys = [
            "ENV_NAME",
            "DEBUG",
            "FACE_DISTANCE_THRESHOLD",
            "FACE_MATCH_MARGIN",
            "MAX_FACE_SAMPLES",
            "MIN_FACE_SAMPLES",
            "INSIGHTFACE_MODEL",
            "INSIGHTFACE_PROVIDERS",
            "LIVENESS_ENABLED",
            "LIVENESS_CHALLENGE_COUNT",
            "SESSION_COOKIE_SECURE",
            "RATELIMIT_ENABLED",
            "STORE_FACE_IMAGES",
            "SECURITY_HEADERS_ENABLED",
            "TRUSTED_PROXY_COUNT",
        ]
        click.echo(
            f"{'DATABASE_URL':<28} {safe_db_label(app.config['SQLALCHEMY_DATABASE_URI'])}"
        )
        click.echo(
            f"{'SECRET_KEY':<28} {'set (' + str(len(app.config['SECRET_KEY'])) + ' chars)'}"
        )
        for key in keys:
            click.echo(f"{key:<28} {app.config.get(key)}")
