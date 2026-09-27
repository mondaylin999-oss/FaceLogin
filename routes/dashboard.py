"""
The signed-in area: dashboard, login history and profile.

Every query in this module is keyed by ``current_user.id``.  There is no route
here that takes a user id from the URL, so one account can never read another
account's history (requirement 20).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from flask import (
    abort,
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from services import auth_service, login_service, session_service

logger = logging.getLogger(__name__)

bp = Blueprint("dashboard", __name__)


@bp.get("/security")
@login_required
def security_dashboard():
    """Read-only, account-scoped security overview with minimized metadata."""
    from models.login_log import LoginLog
    from services import passkey_service
    from services.incident_service import face_login_enabled

    sessions = session_service.active_sessions_for_user(current_user)
    sessions.sort(key=lambda item: not item["is_current"])
    # SQLite may return timezone-naive values even though storage is UTC.
    for item in sessions[:5]:
        activity = datetime.fromisoformat(item["last_activity_at"])
        if activity.tzinfo is None:
            item["last_activity_at"] = activity.replace(tzinfo=timezone.utc).isoformat()
    failures = LoginLog.query.filter(
        LoginLog.user_id == current_user.id,
        LoginLog.success.is_(False),
        LoginLog.login_time >= datetime.now(timezone.utc) - timedelta(days=7),
    )
    failure_count = failures.count()
    recent_failures = (
        failures.order_by(LoginLog.login_time.desc(), LoginLog.id.desc()).limit(5).all()
    )
    response = current_app.make_response(
        render_template(
            "security.html",
            session_count=len(sessions),
            security_sessions=sessions[:5],
            recent_logins=login_service.recent_logins(current_user, limit=5),
            failure_count=failure_count,
            recent_failures=recent_failures,
            passkey_count=len(current_user.passkeys),
            passkeys_available=passkey_service.generate_authentication_options
            is not None,
            face_registered=current_user.has_face,
            face_allowed=face_login_enabled(current_app.config),
        )
    )
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.route("/diagnostics", methods=["GET"])
@login_required
def diagnostics():
    from services.diagnostics_service import (
        can_view_diagnostics,
        dependency_diagnostics,
    )

    if not can_view_diagnostics(current_user, current_app.config):
        abort(403)
    response = current_app.make_response(
        render_template(
            "diagnostics.html",
            checks=dependency_diagnostics(current_app),
        )
    )
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.route("/")
def index():
    """Send visitors to the right place depending on their session."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard"))
    return redirect(url_for("auth.login"))


@bp.route("/dashboard")
@login_required
def dashboard():
    """Overview cards plus the five most recent sign-ins."""
    stats = login_service.login_statistics(current_user)
    recent = login_service.recent_logins(current_user, limit=5)
    previous = login_service.last_login_before_current(current_user)
    current_entry = recent[0] if recent else None

    return render_template(
        "dashboard.html",
        stats=stats,
        recent_logins=recent,
        last_login=previous,
        current_method=current_entry.login_method if current_entry else None,
        face_registered=current_user.has_face,
        face_samples=current_user.active_face_count,
    )


@bp.route("/login-history")
@login_required
def login_history():
    """A paginated table of the signed-in user's own history."""
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1

    pagination = login_service.history_page(
        current_user,
        page=page,
        per_page=int(current_app.config["LOGIN_HISTORY_PAGE_SIZE"]),
    )
    return render_template(
        "login_history.html",
        pagination=pagination,
        entries=pagination.items,
        stats=login_service.login_statistics(current_user),
    )


@bp.route("/profile")
@login_required
def profile():
    """Account details, face-profile status and the privacy controls."""
    return render_template(
        "profile.html",
        face_registered=current_user.has_face,
        face_samples=current_user.active_face_count,
        stats=login_service.login_statistics(current_user),
        passkeys=[item.to_safe_dict() for item in current_user.passkeys],
        face_details=[
            face.to_safe_dict()
            for face in sorted(current_user.faces, key=lambda f: f.sample_index)
            if face.is_active
        ],
    )


@bp.get("/sessions")
@login_required
def sessions():
    """Show this account's active browsers with minimized metadata."""
    return render_template(
        "sessions.html",
        sessions=session_service.active_sessions_for_user(current_user),
        idle_timeout_minutes=int(current_app.config["SESSION_IDLE_TIMEOUT_MINUTES"]),
        absolute_timeout_minutes=int(
            current_app.config["SESSION_ABSOLUTE_TIMEOUT_MINUTES"]
        ),
    )


@bp.post("/sessions/<int:record_id>/revoke")
@login_required
def revoke_session(record_id: int):
    """Revoke one owned session, never the browser making the request."""
    result = session_service.revoke_other_session(current_user, record_id)
    if result == "revoked":
        flash("That session has been signed out.", "success")
    elif result == "current_session":
        flash("Use Sign out to end your current session.", "warning")
    else:
        flash("That session was not found or was already revoked.", "warning")
    return redirect(url_for("dashboard.sessions"))


@bp.post("/sessions/revoke-others")
@login_required
def revoke_other_sessions():
    """Revoke every owned session except the current browser."""
    count = session_service.revoke_all_other_sessions(current_user)
    if count:
        flash(
            f"Signed out {count} other session{'s' if count != 1 else ''}.", "success"
        )
    else:
        flash("There are no other active sessions.", "info")
    return redirect(url_for("dashboard.sessions"))


@bp.route("/profile/password", methods=["POST"])
@login_required
def change_password():
    """Change the account password after re-verifying the current one."""
    result = auth_service.change_password(
        current_user,
        request.form.get("current_password", ""),
        request.form.get("new_password", ""),
        request.form.get("confirm_password", ""),
    )
    if result.ok:
        user = current_user._get_current_object()
        session_service.rotate_authenticated_session(
            user,
            "password_changed",
            revoke_others=True,
        )
    flash(result.message, "success" if result.ok else "error")
    return redirect(url_for("dashboard.profile"))


@bp.route("/privacy")
def privacy():
    """What is stored, why, and how to delete it. Readable without an account."""
    return render_template(
        "privacy.html",
        store_images=bool(current_app.config["STORE_FACE_IMAGES"]),
        retention_days=int(current_app.config["FACE_IMAGE_RETENTION_DAYS"]),
        model=current_app.config["INSIGHTFACE_MODEL"],
    )
