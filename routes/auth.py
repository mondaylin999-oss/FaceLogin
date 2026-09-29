"""
Registration, password sign-in and sign-out.

Face sign-in lives in :mod:`routes.face`; this module owns everything that can
be done with a username and a password alone.
"""

from __future__ import annotations

import logging
from flask.typing import ResponseReturnValue
from flask import Response

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, logout_user

from extensions import limiter
from models.login_log import LoginMethod
from services import auth_service, login_service, session_service
from services.health_service import is_application_ready
from services.security_event_service import record_security_event
from services.i18n import clear_session_preserving_language

logger = logging.getLogger(__name__)

bp = Blueprint("auth", __name__)


def _login_limit() -> str:
    return current_app.config["RATELIMIT_LOGIN"]


def _register_limit() -> str:
    return current_app.config["RATELIMIT_REGISTER"]


def _after_login_target() -> str:
    """Where to send a user once they are signed in."""
    target = request.args.get("next") or request.form.get("next")
    return auth_service.resolve_after_login_target(target)


# ---------------------------------------------------------------------- #
# Registration                                                           #
# ---------------------------------------------------------------------- #
@bp.route("/register", methods=["GET", "POST"])
@limiter.limit(_register_limit, methods=["POST"])
def register() -> ResponseReturnValue:
    """Create an account, then send the user straight to face enrolment."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard"))

    if request.method == "GET":
        return render_template("register.html")

    username = request.form.get("username", "")
    password = request.form.get("password", "")
    confirmation = request.form.get("confirm_password", "")

    result = auth_service.register_user(username, password, confirmation)
    if not result.ok:
        flash(result.message, "error")
        # The username is echoed back so the form is not cleared; the password
        # deliberately is not.
        return render_template("register.html", username=username), 400

    assert result.user is not None
    session_service.rotate_authenticated_session(result.user, "registration")
    login_service.record_login(result.user, LoginMethod.PASSWORD, detail="registration")
    record_security_event(result.user, "login_success", details="registration")

    flash("Welcome to FaceLogin. Let's set up face sign-in.", "success")
    return redirect(url_for("face.face_register"))


# ---------------------------------------------------------------------- #
# Sign in                                                                #
# ---------------------------------------------------------------------- #
@bp.route("/login", methods=["GET", "POST"])
@limiter.limit(_login_limit, methods=["POST"])
def login() -> ResponseReturnValue:
    """The landing page: choose face sign-in, or type a password."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard"))

    if request.method == "GET":
        return render_template("login.html", next=request.args.get("next", ""))

    return _handle_password_login("login.html")


@bp.route("/password-login", methods=["GET", "POST"])
@limiter.limit(_login_limit, methods=["POST"])
def password_fallback() -> ResponseReturnValue:
    """Shown after face recognition fails. Same checks, different wording."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard"))

    if request.method == "GET":
        return render_template(
            "password_fallback.html",
            next=request.args.get("next", ""),
            reason=request.args.get("reason", ""),
        )

    return _handle_password_login("password_fallback.html")


def _handle_password_login(template: str) -> ResponseReturnValue:
    """Shared POST handling for both password forms."""
    username = request.form.get("username", "")
    password = request.form.get("password", "")

    result = auth_service.process_password_login(username, password)
    if not result.ok:
        # The attempt is recorded against the account when we can identify it,
        # so a user can see failed attempts in their own history.
        known = auth_service.find_by_username(username)
        login_service.record_login(
            known, LoginMethod.PASSWORD, success=False, detail=result.code or "failed"
        )
        flash(result.message, "error")
        return (
            render_template(
                template, username=username, next=request.form.get("next", "")
            ),
            401,
        )

    assert result.user is not None
    session_service.rotate_authenticated_session(result.user, "password_login")
    login_service.record_login(result.user, LoginMethod.PASSWORD)
    record_security_event(result.user, "login_success", details="password")

    flash(f"Welcome back, {result.user.username}.", "success")
    return redirect(_after_login_target())


# ---------------------------------------------------------------------- #
# Sign out                                                               #
# ---------------------------------------------------------------------- #
@bp.route("/logout", methods=["POST"])
@login_required
def logout() -> ResponseReturnValue:
    """End the session. POST only, so a stray link cannot sign anyone out."""
    user = current_user._get_current_object()
    user_id = current_user.get_id()
    session_service.revoke_current_session("logout")
    record_security_event(user, "logout", details="logout")
    logout_user()
    clear_session_preserving_language()
    logger.info("Signed out user_id=%s", user_id)
    flash("You have been signed out.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/logout", methods=["GET"])
def logout_get() -> ResponseReturnValue:
    """A GET on /logout is not an action -- send the user somewhere sensible."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard"))
    return redirect(url_for("auth.login"))


@bp.route("/api/health", methods=["GET"])
@bp.route("/api/ready", methods=["GET"])
@limiter.exempt
def health() -> Response:
    """Public readiness, with no dependency names or diagnostic details."""
    from flask import jsonify

    ready = is_application_ready(current_app)
    response = jsonify({"status": "ready" if ready else "not_ready"})
    response.status_code = 200 if ready else 503
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/api/live", methods=["GET"])
@limiter.exempt
def liveness_probe() -> Response:
    """Process responsiveness only: no database, filesystem or model access."""
    from flask import jsonify

    response = jsonify({"status": "alive"})
    response.headers["Cache-Control"] = "no-store"
    return response
