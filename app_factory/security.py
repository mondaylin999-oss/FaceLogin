from __future__ import annotations

import logging

from flask import Flask, current_app, g, render_template, request
from flask_login import current_user, logout_user
from flask_wtf.csrf import CSRFError
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from extensions import db
from app_factory.logging_setup import ensure_request_log_context
from services.domain_models import ApiError
from services.exceptions import AppError
from utils.security import generate_csp_nonce


def wants_json() -> bool:
    """True when the caller is the AJAX layer rather than a browser page load."""
    if request.path.startswith("/api/"):
        return True
    if request.is_json:
        return True
    accept = request.accept_mimetypes
    return accept.best == "application/json" and not accept.accept_html


def register_request_hooks(app: Flask) -> None:
    @app.before_request
    def _start_request_log_context() -> None:
        ensure_request_log_context()

    @app.before_request
    def _assign_csp_nonce() -> None:
        request.csp_nonce = generate_csp_nonce()  # type: ignore[attr-defined]

    @app.before_request
    def _validate_database_session() -> None:
        if request.endpoint in {"auth.health", "auth.liveness_probe"}:
            return
        if not current_user.is_authenticated:
            return
        from services import session_service

        if not session_service.validate_and_touch(current_user):
            logout_user()
            from services.i18n import clear_session_preserving_language

            clear_session_preserving_language()

    @app.after_request
    def _log_completed_request(response):
        ensure_request_log_context()
        response.headers["X-Request-ID"] = g.request_id
        logging.getLogger("facelogin.http").info(
            "HTTP request completed",
            extra={
                "event": "http.request.completed",
                "method": request.method,
                "status_code": response.status_code,
            },
        )
        return response

    @app.context_processor
    def _template_globals() -> dict:
        from datetime import datetime, timezone
        from flask_wtf.csrf import generate_csrf
        from services.diagnostics_service import can_view_diagnostics
        from services.incident_service import face_login_enabled

        return {
            "app_name": "FaceLogin",
            "csrf_token": generate_csrf,
            "csp_nonce": getattr(request, "csp_nonce", ""),
            "current_year": datetime.now(timezone.utc).year,
            "liveness_enabled": bool(current_app.config["LIVENESS_ENABLED"]),
            "diagnostics_allowed": can_view_diagnostics(
                current_user, current_app.config
            ),
            "face_login_enabled": face_login_enabled(current_app.config),
        }


def register_error_handlers(app: Flask) -> None:
    """User-friendly pages for humans, JSON for the API, tracebacks for nobody."""
    import logging

    logger = logging.getLogger("facelogin")

    def respond(status: int, message: str, code: str, title: str, hint: str = ""):
        if wants_json():
            return ApiError(message=message, code=code, status=status).as_response()
        return (
            render_template(
                "error.html",
                status=status,
                title=title,
                message=message,
                hint=hint,
                retry_url=(
                    request.path
                    if status == 503
                    and request.method == "GET"
                    and request.path.startswith("/")
                    and not request.path.startswith("//")
                    and "\\" not in request.path
                    else None
                ),
            ),
            status,
        )

    @app.errorhandler(400)
    def bad_request(_error):
        return respond(
            400, "That request could not be understood.", "bad_request", "Bad request"
        )

    @app.errorhandler(401)
    def unauthorised(_error):
        return respond(
            401,
            "You need to sign in to see that page.",
            "unauthorized",
            "Sign in required",
        )

    @app.errorhandler(403)
    def forbidden(_error):
        return respond(
            403, "You do not have access to that page.", "forbidden", "Not allowed"
        )

    @app.errorhandler(404)
    def not_found(_error):
        return respond(
            404,
            "We could not find that page.",
            "not_found",
            "Page not found",
            "Check the address, or go back to your dashboard.",
        )

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return respond(
            405, "That action is not allowed here.", "method_not_allowed", "Not allowed"
        )

    @app.errorhandler(413)
    def payload_too_large(_error):
        return respond(
            413,
            "That image is too large. Please try again.",
            "too_large",
            "Upload too large",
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
        logger.warning(
            "CSRF validation failed", extra={"event": "security.csrf_failed"}
        )
        return respond(
            400,
            "Your session expired. Please reload the page and try again.",
            "csrf_error",
            "Session expired",
        )

    @app.errorhandler(AppError)
    def app_error(error: AppError):
        logger.warning(
            "Application request failed",
            extra={"event": "application.error", "error_type": error.code},
        )
        title = {
            400: "Bad request",
            401: "Sign in required",
            403: "Not allowed",
            404: "Page not found",
            429: "Slow down",
            500: "Server error",
            503: "Service unavailable",
        }.get(error.http_status, "Error")
        return respond(
            error.http_status,
            error.safe_message,
            error.code,
            title,
            error.remediation_hint or "",
        )

    @app.errorhandler(SQLAlchemyError)
    def database_error(error: SQLAlchemyError):
        from services.metrics import record_database_failure

        record_database_failure(error)
        db.session.rollback()
        logger.exception(
            "Database request failed",
            extra={"event": "database.error", "error_type": type(error).__name__},
        )
        return respond(
            503,
            "The database is unavailable right now. Please try again shortly.",
            "database_unavailable",
            "Service unavailable",
            "Wait a moment, then try loading the page again. If you were saving a change, "
            "check your profile or history before submitting it again. If the problem "
            "continues, contact the site administrator; you do not need to change your device settings.",
        )

    @app.errorhandler(Exception)
    def unexpected_error(error: Exception):
        if isinstance(error, HTTPException):
            return error
        db.session.rollback()
        logger.exception(
            "Unhandled request error",
            extra={
                "event": "application.unhandled_error",
                "error_type": type(error).__name__,
            },
        )
        if app.debug:
            raise error
        return respond(
            500,
            "Something went wrong on our side. The error has been logged.",
            "server_error",
            "Server error",
        )
