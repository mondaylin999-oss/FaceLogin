"""
Face enrolment and face sign-in.

Every endpoint in this module follows the same contract:

* the browser sends a JPEG data URL and nothing else;
* the browser receives a JSON verdict and nothing else.

No embedding, no image, no hash and no other user's data ever crosses that
boundary (requirements 29 and 50).
"""

from __future__ import annotations

import logging

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required

from extensions import limiter
from models.login_log import LoginMethod
from services import identity_service, liveness, login_service, session_service
from services.face_service import FaceError, get_face_service
from services.metrics import (
    measure_face_processing,
    record_face_failure,
    record_face_engine_failure,
)
from services.incident_service import face_login_enabled
from services.security_event_service import record_security_event
from services.liveness import challenge_store
from utils.responses import fail, ok

logger = logging.getLogger(__name__)

bp = Blueprint("face", __name__)

#: Key under which the current attempt's token is kept in the Flask session.
#: The token is opaque; the biometric state it points at stays on the server.
_CHALLENGE_KEY = "face_login_challenge"


def _face_login_limit() -> str:
    return current_app.config["RATELIMIT_FACE_LOGIN"]


def _disabled_face_login():
    challenge_store.discard(session.pop(_CHALLENGE_KEY, None))
    response, status = fail(
        "Face sign-in is temporarily disabled. Use your password or passkey.",
        code="face_login_disabled",
        status=503,
        fallback_url=url_for("auth.login"),
    )
    response.headers["Cache-Control"] = "no-store"
    return response, status


def _json_body() -> dict:
    """Parse the JSON body, tolerating a missing or wrong content type."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _image_from_body(data: dict) -> str:
    """Pull the frame out of the request body or raise a :class:`FaceError`."""
    image = data.get("image") or data.get("frame")
    if not image or not isinstance(image, str):
        raise FaceError("bad_image", "No camera image was received. Please try again.")
    return image


# ====================================================================== #
# Enrolment (authenticated)                                              #
# ====================================================================== #
@bp.route("/face/register", methods=["GET"])
@login_required
def face_register():
    """The enrolment page. Also used for re-registration."""
    return render_template(
        "face_register.html",
        target_samples=current_app.config["MAX_FACE_SAMPLES"],
        min_samples=current_app.config["MIN_FACE_SAMPLES"],
        is_reregistration=current_user.has_face,
    )


@bp.route("/api/face/register/start", methods=["POST"])
@login_required
def api_register_start():
    """Discard any half-finished run and begin a new one."""
    if _json_body().get("biometric_consent") is not True:
        return fail(
            "Confirm biometric storage before starting.",
            code="consent_required",
            status=400,
        )
    state = identity_service.start_enrollment(current_user)
    session["face_enrollment_consent"] = True
    return ok("Ready to capture.", progress=state.to_dict())


@bp.route("/api/face/register", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
@measure_face_processing("enrollment")
def api_register_sample():
    """Validate and stage one captured frame."""
    try:
        image = _image_from_body(_json_body())
        state, sample = identity_service.add_sample(current_user, image)
    except FaceError as exc:
        record_face_failure("quality_failures", exc.code)
        return fail(exc.message, code=exc.code, status=400)
    except RuntimeError as exc:
        record_face_engine_failure()
        logger.error("Face pipeline unavailable during enrolment: %s", exc)
        return fail(
            "Face recognition is unavailable right now. Please try again later.",
            code="engine_unavailable",
            status=503,
        )

    message = (
        f"Face captured successfully ({state.captured} of {state.target})."
        if not state.can_finish
        else f"Face captured successfully ({state.captured} of {state.target}). You can save now."
    )
    return ok(
        message,
        progress=state.to_dict(),
        # A coarse 0-100 quality figure for the progress bar. It is derived
        # from the detector score, not from the biometric vector.
        quality=round(min(1.0, sample.det_score) * 100),
    )


@bp.route("/api/face/register/complete", methods=["POST"])
@login_required
def api_register_complete():
    """Swap the staged samples in for the previous ones."""
    if session.get("face_enrollment_consent") is not True:
        return fail(
            "Start enrollment with biometric consent first.",
            code="consent_required",
            status=400,
        )
    try:
        count = identity_service.finalise_enrollment(current_user)
    except FaceError as exc:
        return fail(exc.message, code=exc.code, status=400)

    user = current_user._get_current_object()
    session.pop("face_enrollment_consent", None)
    session_service.rotate_authenticated_session(user, "face_enrollment")
    record_security_event(user, "face_enrolled", details="explicit_consent_v1")
    logger.info("Face enrolment finalised for user_id=%s", user.id)
    return ok(
        f"Face registration complete. {count} samples saved.",
        redirect=url_for("dashboard.dashboard"),
        samples=count,
    )


@bp.route("/api/face/register/cancel", methods=["POST"])
@login_required
def api_register_cancel():
    """Throw away a run the user abandoned."""
    removed = identity_service.cancel_enrollment(current_user)
    session.pop("face_enrollment_consent", None)
    return ok("Capture cancelled.", removed=removed)


@bp.route("/api/face/reregister", methods=["POST"])
@login_required
def api_reregister():
    """Start replacing an existing face profile.

    The user must already be signed in, which is what stops anyone from
    altering somebody else's biometric data (requirement 22).  The previous
    samples are **not** deleted here -- they keep working until the new set is
    finalised.
    """
    if _json_body().get("biometric_consent") is not True:
        return fail(
            "Confirm biometric storage before starting.",
            code="consent_required",
            status=400,
        )
    state = identity_service.start_enrollment(current_user)
    session["face_enrollment_consent"] = True
    logger.info("Face re-registration started for user_id=%s", current_user.id)
    return ok(
        "Ready to capture a new face profile.",
        progress=state.to_dict(),
        redirect=url_for("face.face_register"),
    )


@bp.route("/api/face/delete", methods=["POST"])
@login_required
def api_delete_face():
    """Erase every face embedding belonging to the signed-in user.

    Re-entering the password is required: biometric deletion is irreversible,
    and a borrowed unlocked browser should not be enough to do it.
    """
    data = _json_body()
    password = data.get("password") or request.form.get("password") or ""
    if not current_user.check_password(password):
        login_service.record_login(
            current_user, LoginMethod.FACE, success=False, detail="invalid_credentials"
        )
        record_security_event(
            current_user, "failed_face_login", details="invalid_credentials"
        )
        return fail(
            "Your password is incorrect.", code="invalid_credentials", status=403
        )

    removed = identity_service.delete_face_data(current_user)
    session.pop("face_enrollment_consent", None)
    if removed == 0:
        return ok("There was no face data to delete.", removed=0)
    record_security_event(current_user, "face_deleted", details="face_deleted")
    return ok(
        "Your face data has been permanently deleted. "
        "You can still sign in with your password.",
        removed=removed,
    )


@bp.route("/api/face/status", methods=["GET"])
@login_required
def api_face_status():
    """What the profile page shows about the signed-in user's face profile."""
    samples = [
        face.to_safe_dict()
        for face in sorted(current_user.faces, key=lambda f: f.sample_index)
        if face.is_active
    ]
    return ok(
        "",
        registered=bool(samples),
        count=len(samples),
        samples=samples,
        staged=identity_service.progress(current_user).to_dict(),
    )


# ====================================================================== #
# Face sign-in (anonymous)                                               #
# ====================================================================== #
@bp.route("/face/login", methods=["GET"])
def face_login():
    """The camera sign-in page."""
    if not face_login_enabled(current_app.config):
        challenge_store.discard(session.pop(_CHALLENGE_KEY, None))
        response = current_app.make_response(
            (render_template("face_login_disabled.html"), 503)
        )
        response.headers["Cache-Control"] = "no-store"
        return response
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard"))
    return render_template(
        "face_login.html",
        liveness_enabled=bool(current_app.config["LIVENESS_ENABLED"]),
        next=request.args.get("next", ""),
    )


@bp.route("/api/face/login/challenge", methods=["POST"])
@limiter.limit(_face_login_limit)
def api_face_challenge():
    """Begin an attempt and hand back the first instruction."""
    if not face_login_enabled(current_app.config):
        return _disabled_face_login()
    if current_user.is_authenticated:
        return ok("Already signed in.", redirect=url_for("dashboard.dashboard"))

    # Abandon any previous attempt belonging to this browser.
    challenge_store.discard(session.pop(_CHALLENGE_KEY, None))

    if not current_app.config["LIVENESS_ENABLED"]:
        return ok(
            "Look at the camera.",
            liveness=False,
            state={
                "complete": False,
                "step": 0,
                "total": 1,
                "action": "center",
                "instruction": "Look straight at the camera.",
                "hint": "Hold still while we check.",
            },
        )

    attempt = challenge_store.create_random(
        int(current_app.config["LIVENESS_CHALLENGE_COUNT"]),
        int(current_app.config["LIVENESS_TIMEOUT_SECONDS"]),
    )
    session[_CHALLENGE_KEY] = attempt.challenge_id
    return ok("", liveness=True, state=attempt.public_state())


@bp.route("/api/face/login", methods=["POST"])
@limiter.limit(_face_login_limit)
@measure_face_processing("login")
def api_face_login():
    """Process one frame of a face sign-in attempt.

    While liveness challenges remain, this returns the next instruction.  On
    the final frame it identifies the user **across every enrolled account** --
    the request never names a user (requirement 17).
    """
    if not face_login_enabled(current_app.config):
        return _disabled_face_login()
    if current_user.is_authenticated:
        return ok("Already signed in.", redirect=url_for("dashboard.dashboard"))

    service = get_face_service(current_app.config)

    try:
        image = _image_from_body(_json_body())
        sample = service.analyse_payload(image)
    except FaceError as exc:
        record_face_failure("quality_failures", exc.code)
        return fail(exc.message, code=exc.code, status=400)
    except RuntimeError as exc:
        record_face_engine_failure()
        logger.error("Face pipeline unavailable during sign-in: %s", exc)
        return fail(
            "Face sign-in is unavailable right now. Please use your password.",
            code="engine_unavailable",
            status=503,
        )

    # ---- Liveness disabled: one frame decides -------------------------
    if not current_app.config["LIVENESS_ENABLED"]:
        return _finish_face_login([sample.embedding], sample.embedding)

    # ---- Liveness enabled: walk the challenge sequence ----------------
    attempt = challenge_store.get(session.get(_CHALLENGE_KEY))
    if attempt is None:
        record_face_failure("liveness_failures", "challenge_expired")
        session.pop(_CHALLENGE_KEY, None)
        login_service.record_login(
            None, LoginMethod.FACE, success=False, detail="challenge_expired"
        )
        record_security_event(None, "failed_face_login", details="challenge_expired")
        return fail(
            "That sign-in attempt timed out. Please start again.",
            code="challenge_expired",
            status=409,
        )

    attempt.attempts += 1
    if attempt.attempts > int(current_app.config["LIVENESS_MAX_ATTEMPTS"]):
        record_face_failure("liveness_failures", "attempts_exhausted")
        challenge_store.discard(attempt.challenge_id)
        session.pop(_CHALLENGE_KEY, None)
        login_service.record_login(
            None, LoginMethod.FACE, success=False, detail="liveness_exhausted"
        )
        record_security_event(None, "failed_face_login", details="liveness_exhausted")
        return fail(
            "The liveness check did not pass. Please use your password.",
            code="liveness_failed",
            status=401,
        )

    passed, message = liveness.evaluate(
        attempt.current_key, sample.yaw, current_app.config
    )
    if not passed:
        record_face_failure("liveness_failures", "step_rejected")
        return ok(message, passed=False, state=attempt.public_state())

    attempt.embeddings.append(sample.embedding)
    attempt.step += 1

    if not attempt.complete:
        state = attempt.public_state()
        return ok(state["instruction"], passed=True, state=state)

    probes = list(attempt.embeddings)
    final_probe = probes[-1]
    challenge_store.discard(attempt.challenge_id)
    session.pop(_CHALLENGE_KEY, None)
    return _finish_face_login(probes, final_probe)


def _finish_face_login(probes: list, final_probe):
    """Identify, then sign the user in (or refuse)."""
    if not face_login_enabled(current_app.config):
        return _disabled_face_login()
    result = identity_service.identify(probes)
    if not face_login_enabled(current_app.config):
        return _disabled_face_login()
    if result.reason == "ambiguous":
        record_face_failure("uncertain_matches", "ambiguous")

    from extensions import db
    from models.user import User  # local import keeps the module import graph flat

    if result.reason == "inactive_account":
        user = db.session.get(User, result.user_id)
        if user is not None:
            login_service.record_login(
                user, LoginMethod.FACE, success=False, detail="inactive_account"
            )
            record_security_event(user, "failed_face_login", details="inactive_account")
        else:
            login_service.record_login(
                None, LoginMethod.FACE, success=False, detail="inactive_account"
            )
            record_security_event(None, "failed_face_login", details="inactive_account")
        logger.info(
            "Face sign-in refused (%s, best distance=%s)",
            result.reason,
            f"{result.distance:.4f}" if result.distance is not None else "n/a",
        )
        return fail(
            "Face not recognized.",
            code="no_match",
            status=401,
            fallback_url=url_for("auth.password_fallback", reason="face"),
            retry_url=url_for("face.face_login"),
        )

    if not result.matched or result.user_id is None:
        detail = (
            result.reason
            if result.reason in {"ambiguous", "no_enrolled_faces"}
            else "no_match"
        )
        login_service.record_login(None, LoginMethod.FACE, success=False, detail=detail)
        record_security_event(None, "failed_face_login", details=detail)
        logger.info(
            "Face sign-in refused (%s, best distance=%s)",
            result.reason,
            f"{result.distance:.4f}" if result.distance is not None else "n/a",
        )
        return fail(
            "Face not recognized.",
            code="no_match",
            status=401,
            fallback_url=url_for("auth.password_fallback", reason="face"),
            retry_url=url_for("face.face_login"),
        )

    user = db.session.get(User, result.user_id)

    # The final, frontal frame must also match the account on its own. The
    # earlier turned-head frames are for liveness, not for the identity call.
    confirmed, distance = identity_service.verify_against_user(user, final_probe)
    if not confirmed:
        record_face_failure("uncertain_matches", "final_confirmation")
        login_service.record_login(
            user, LoginMethod.FACE, success=False, detail="final_frame"
        )
        record_security_event(user, "failed_face_login", details="final_frame")
        return fail(
            "Face not recognized.",
            code="no_match",
            status=401,
            fallback_url=url_for("auth.password_fallback", reason="face"),
            retry_url=url_for("face.face_login"),
        )

    if not face_login_enabled(current_app.config):
        return _disabled_face_login()
    session_service.rotate_authenticated_session(user, "face_login")
    login_service.record_login(user, LoginMethod.FACE)
    record_security_event(user, "login_success", details="face")
    logger.info(
        "Face sign-in succeeded for user_id=%s (distance=%.4f)",
        user.id,
        distance if distance is not None else -1.0,
    )

    return ok(
        f"Welcome back, {user.username}.",
        redirect=url_for("dashboard.dashboard"),
        username=user.username,
        # A rounded 0-100 confidence figure. This is a score, not biometric
        # data: it cannot be inverted back into a face.
        confidence=round((result.confidence or 0.0) * 100),
    )
