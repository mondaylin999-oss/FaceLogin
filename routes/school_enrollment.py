"""Staff-supervised identity and face-profile verification for school records."""

from __future__ import annotations

import hmac
import logging
from datetime import datetime, timezone

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required

from extensions import limiter
from extensions import db
from models.school import ClassEnrollment, SchoolClass, Student
from services import (
    identity_service,
    liveness,
    school_face_service,
    school_policy_service,
)
from services.face_service import FaceError, get_face_service
from services.liveness import challenge_store
from services.security_event_service import record_security_event
from utils.responses import fail, ok
from utils.transactions import transactional

bp = Blueprint("school_enrollment", __name__)
logger = logging.getLogger(__name__)
_ATTEMPT_KEY = "school_face_verification"


def _require_school_feature():
    if not (
        current_app.config["SCHOOL_ENROLLMENT_ENABLED"]
        and current_app.config["SCHOOL_SAFEGUARDS_ENABLED"]
    ):
        abort(404)


def _teacher():
    _require_school_feature()
    teacher = school_face_service.teacher_for_user(current_user)
    if teacher is None:
        abort(403)
    return teacher


def _student_for_teacher(teacher, student_id):
    student = school_face_service.student_for_teacher(teacher, student_id)
    if student is None:
        abort(404)
    return student


def _end_attempt():
    context = session.pop(_ATTEMPT_KEY, None)
    if isinstance(context, dict):
        challenge_store.discard(context.get("challenge_id"))


@bp.app_context_processor
def school_navigation():
    if not current_app.config["SCHOOL_SAFEGUARDS_ENABLED"]:
        return {"school_staff": False, "school_biometric_student": False}
    if not current_user.is_authenticated:
        return {"school_staff": False, "school_biometric_student": False}
    return {
        "school_staff": bool(
            current_app.config["SCHOOL_ENROLLMENT_ENABLED"]
            and school_face_service.teacher_for_user(current_user) is not None
        ),
        "school_biometric_student": Student.query.filter_by(
            user_id=current_user.id, is_active=True
        ).first()
        is not None,
    }


@bp.get("/school/biometrics")
@login_required
def student_biometric_choice():
    if not current_app.config["SCHOOL_SAFEGUARDS_ENABLED"]:
        abort(404)
    student = Student.query.filter_by(
        user_id=current_user.id, is_active=True
    ).one_or_none()
    if student is None:
        abort(403)
    response = current_app.make_response(
        render_template("school_biometric_choice.html", student=student)
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.post("/school/biometrics/opt-out")
@login_required
@limiter.limit("5 per hour")
def student_biometric_opt_out():
    if not current_app.config["SCHOOL_SAFEGUARDS_ENABLED"]:
        abort(404)
    student = Student.query.filter_by(
        user_id=current_user.id, is_active=True
    ).one_or_none()
    if student is None:
        abort(403)
    if request.form.get("confirm") != "DELETE FACE" or not current_user.check_password(
        request.form.get("password", "")
    ):
        abort(400)
    # Record withdrawal first so even a storage failure cannot continue school
    # face matching while cleanup needs operator attention.
    with transactional("recording student biometric opt-out"):
        student.biometric_opted_out = True
        student.biometric_opted_out_at = datetime.now(timezone.utc)
        db.session.add(student)
    record_security_event(
        current_user, "school_biometric_opt_out", details="student_requested"
    )
    try:
        removed = identity_service.delete_face_data(current_user)
    except Exception:
        logger.exception("School biometric opt-out cleanup failed")
        flash(
            "School facial recognition is disabled, but face-data deletion did not finish. Contact the school administrator for cleanup.",
            "error",
        )
        return redirect(url_for("school_enrollment.student_biometric_choice"))
    flash(
        f"School facial recognition disabled. {removed} face sample(s) deleted; password and passkey sign-in remain available.",
        "success",
    )
    return redirect(url_for("school_enrollment.student_biometric_choice"))


@bp.get("/school/enrollment")
@login_required
def roster():
    teacher = _teacher()
    students = (
        Student.query.join(ClassEnrollment, ClassEnrollment.student_id == Student.id)
        .join(SchoolClass, SchoolClass.id == ClassEnrollment.class_id)
        .filter(
            SchoolClass.teacher_id == teacher.id,
            SchoolClass.is_active.is_(True),
            ClassEnrollment.is_active.is_(True),
            Student.is_active.is_(True),
        )
        .distinct()
        .order_by(Student.student_number)
        .all()
    )
    rows = [
        {
            "student": student,
            "face_ready": bool(
                (user := school_face_service.linked_user(student)) and user.has_face
            ),
            "verified": school_face_service.is_school_face_verified(student),
        }
        for student in students
    ]
    response = current_app.make_response(
        render_template(
            "school_enrollment.html",
            rows=rows,
            biometric_policy_ready=school_policy_service.policy_ready(),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.get("/school/students/<int:student_id>/verify-face")
@login_required
def verify_page(student_id: int):
    teacher = _teacher()
    student = _student_for_teacher(teacher, student_id)
    user = school_face_service.linked_user(student)
    response = current_app.make_response(
        render_template(
            "school_face_verify.html",
            student=student,
            face_ready=bool(user and user.has_face),
            biometric_policy_ready=school_policy_service.policy_ready(),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.post("/api/school/students/<int:student_id>/verify-face/challenge")
@login_required
@limiter.limit("5 per minute")
def start_verification(student_id: int):
    teacher = _teacher()
    student = _student_for_teacher(teacher, student_id)
    if not school_policy_service.policy_ready() or student.biometric_opted_out:
        return fail(
            "School facial recognition is not authorized for this student.", status=403
        )
    user = school_face_service.linked_user(student)
    if not current_app.config["LIVENESS_ENABLED"]:
        return fail("School face verification requires liveness checks.", status=503)
    if user is None or not user.has_face:
        return fail("This student's face profile is not ready.", status=409)
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    number = data.get("student_number", "")
    if not isinstance(number, str) or not hmac.compare_digest(
        number.strip(), student.student_number
    ):
        return fail("Check the student's school ID and try again.", status=400)
    if (
        data.get("identity_checked") is not True
        or data.get("permission_recorded") is not True
    ):
        return fail(
            "Confirm the in-person ID check and recorded permission.", status=400
        )
    password = data.get("staff_password", "")
    if not isinstance(password, str) or not current_user.check_password(password):
        return fail("Staff password was not confirmed.", status=403)
    digest = school_face_service.profile_digest(user.id)
    if digest is None:
        return fail("This student's face profile is not ready.", status=409)
    _end_attempt()
    attempt = challenge_store.create_random(
        max(2, int(current_app.config["LIVENESS_CHALLENGE_COUNT"])),
        int(current_app.config["LIVENESS_TIMEOUT_SECONDS"]),
    )
    session[_ATTEMPT_KEY] = {
        "student_id": student.id,
        "teacher_id": teacher.id,
        "user_id": user.id,
        "profile_digest": digest,
        "challenge_id": attempt.challenge_id,
    }
    return ok("Follow the live camera prompts.", state=attempt.public_state())


@bp.post("/api/school/students/<int:student_id>/verify-face/frame")
@login_required
@limiter.limit("60 per minute")
def verify_frame(student_id: int):
    teacher = _teacher()
    student = _student_for_teacher(teacher, student_id)
    if not school_policy_service.policy_ready() or student.biometric_opted_out:
        _end_attempt()
        return fail(
            "School facial recognition is not authorized for this student.", status=403
        )
    context = session.get(_ATTEMPT_KEY)
    if not isinstance(context, dict) or (
        context.get("student_id") != student.id
        or context.get("teacher_id") != teacher.id
    ):
        return fail("Start a new staff verification attempt.", status=409)
    user = school_face_service.linked_user(student)
    digest = school_face_service.profile_digest(user.id) if user is not None else None
    expected_digest = context.get("profile_digest")
    if (
        user is None
        or context.get("user_id") != user.id
        or digest is None
        or not isinstance(expected_digest, str)
        or not hmac.compare_digest(digest, expected_digest)
    ):
        _end_attempt()
        return fail("The student's face profile changed. Start again.", status=409)
    attempt = challenge_store.get(context.get("challenge_id"))
    if attempt is None:
        _end_attempt()
        return fail("Verification timed out. Start again.", status=409)
    attempt.attempts += 1
    if attempt.attempts > int(current_app.config["LIVENESS_MAX_ATTEMPTS"]):
        _end_attempt()
        return fail("The live scan did not complete. Start again.", status=401)
    data = request.get_json(silent=True)
    payload = data.get("image") if isinstance(data, dict) else None
    if not isinstance(payload, str) or not payload:
        return fail("No camera image was received.", status=400)
    service = get_face_service(current_app.config)
    try:
        sample = service.analyse_payload(payload)
    except FaceError as error:
        return fail(error.message, code=error.code, status=400)
    except RuntimeError:
        logger.exception("School face verification engine unavailable")
        _end_attempt()
        return fail("Face verification is unavailable right now.", status=503)
    if attempt.embeddings and service.cosine_distance(
        sample.embedding, attempt.embeddings[0]
    ) > float(current_app.config["FACE_ENROLL_CONSISTENCY_MAX"]):
        _end_attempt()
        return fail(
            "The scan appears to show different people. Start again.", status=401
        )
    passed, message = liveness.evaluate(
        attempt.current_key, sample.yaw, current_app.config
    )
    if not passed:
        return ok(message, passed=False, state=attempt.public_state())
    attempt.embeddings.append(sample.embedding)
    attempt.step += 1
    if not attempt.complete:
        return ok(
            attempt.public_state()["instruction"],
            passed=True,
            state=attempt.public_state(),
        )
    confirmed, _ = identity_service.verify_against_user(user, sample.embedding)
    if not confirmed:
        _end_attempt()
        return fail(
            "The live face did not match the student's enrolled profile.", status=401
        )
    verification = school_face_service.record_verification(
        teacher, student.id, context["profile_digest"]
    )
    _end_attempt()
    if verification is None:
        return fail("The roster or face profile changed. Start again.", status=409)
    record_security_event(
        current_user, "school_face_verified", details="staff_observed"
    )
    logger.info(
        "School face verified student_id=%s teacher_id=%s",
        student.id,
        teacher.id,
    )
    return ok(
        "Student face profile verified by staff.",
        redirect=url_for("school_enrollment.roster"),
    )
