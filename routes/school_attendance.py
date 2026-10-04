"""Teacher-opened attendance windows and student 1:1 live check-in."""

from __future__ import annotations

import hmac
import logging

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
from models.school import (
    AttendanceWindow,
    ClassEnrollment,
    ScheduledLesson,
    SchoolClass,
)
from services import (
    identity_service,
    liveness,
    school_attendance_service as attendance,
    school_face_service,
    school_policy_service,
)
from services.face_service import FaceError, get_face_service
from services.liveness import challenge_store
from services.security_event_service import record_security_event
from utils.responses import fail, ok

bp = Blueprint("school_attendance", __name__)
logger = logging.getLogger(__name__)
_ATTEMPT_KEY = "school_attendance_attempt"


def _enabled():
    if not (
        current_app.config["SCHOOL_SAFEGUARDS_ENABLED"]
        and current_app.config["SCHOOL_ATTENDANCE_ENABLED"]
        and current_app.config["SCHOOL_ATTENDANCE_REVIEW_ENABLED"]
        and current_app.config["SCHOOL_MANUAL_ATTENDANCE_ENABLED"]
    ):
        abort(404)


def _teacher():
    _enabled()
    teacher = school_face_service.teacher_for_user(current_user)
    if teacher is None:
        abort(403)
    return teacher


def _student():
    _enabled()
    student = attendance.student_for_user(current_user)
    if student is None:
        abort(403)
    return student


def _end_attempt():
    context = session.pop(_ATTEMPT_KEY, None)
    if isinstance(context, dict):
        challenge_store.discard(context.get("challenge_id"))


@bp.app_context_processor
def school_attendance_navigation():
    if not (
        current_app.config["SCHOOL_SAFEGUARDS_ENABLED"]
        and current_app.config["SCHOOL_ATTENDANCE_ENABLED"]
        and current_app.config["SCHOOL_ATTENDANCE_REVIEW_ENABLED"]
        and current_app.config["SCHOOL_MANUAL_ATTENDANCE_ENABLED"]
        and current_user.is_authenticated
    ):
        return {"school_student": False, "school_attendance_staff": False}
    return {
        "school_student": attendance.student_for_user(current_user) is not None,
        "school_attendance_staff": school_face_service.teacher_for_user(current_user)
        is not None,
    }


@bp.get("/school/attendance")
@login_required
def teacher_lessons():
    teacher = _teacher()
    lessons = (
        ScheduledLesson.query.join(
            SchoolClass, SchoolClass.id == ScheduledLesson.class_id
        )
        .filter(SchoolClass.teacher_id == teacher.id)
        .order_by(ScheduledLesson.starts_at.desc())
        .limit(50)
        .all()
    )
    classes = {
        item.id: item
        for item in SchoolClass.query.filter(
            SchoolClass.id.in_([lesson.class_id for lesson in lessons])
        ).all()
    }
    rows = []
    for lesson in lessons:
        window = AttendanceWindow.query.filter_by(lesson_id=lesson.id).first()
        rows.append(
            {
                "lesson": lesson,
                "school_class": classes[lesson.class_id],
                "window": window,
                "open": attendance.window_is_open(lesson, window),
                "can_open": classes[lesson.class_id].is_active
                and window is None
                and lesson.status == "scheduled"
                and attendance._aware(lesson.starts_at)
                <= attendance.utcnow()
                < attendance._aware(lesson.ends_at),
            }
        )
    response = current_app.make_response(
        render_template("school_attendance_teacher.html", rows=rows)
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.post("/school/attendance/<int:lesson_id>/open")
@login_required
@limiter.limit("10 per hour")
def open_window(lesson_id: int):
    teacher = _teacher()
    minutes = max(1, min(15, int(current_app.config["SCHOOL_CHECKIN_WINDOW_MINUTES"])))
    result = attendance.open_window(teacher, lesson_id, current_user.id, minutes)
    if result == "not_found":
        abort(404)
    flash(
        (
            "Attendance window opened."
            if result == "opened"
            else "This lesson cannot be opened now or was already opened."
        ),
        "success" if result == "opened" else "error",
    )
    if result == "opened":
        record_security_event(
            current_user, "attendance_window_opened", details=f"lesson_id={lesson_id}"
        )
    return redirect(url_for("school_attendance.teacher_lessons"))


@bp.post("/school/attendance/<int:lesson_id>/close")
@login_required
def close_window(lesson_id: int):
    teacher = _teacher()
    result = attendance.close_window(teacher, lesson_id)
    if result == "not_found":
        abort(404)
    flash(
        (
            "Attendance window closed."
            if result == "closed"
            else "This window is already closed."
        ),
        "success" if result == "closed" else "error",
    )
    if result == "closed":
        record_security_event(
            current_user, "attendance_window_closed", details=f"lesson_id={lesson_id}"
        )
    return redirect(url_for("school_attendance.teacher_lessons"))


@bp.get("/school/attendance/<int:lesson_id>/review")
@login_required
def review_lesson(lesson_id: int):
    teacher = _teacher()
    lesson = attendance.teacher_lesson(teacher, lesson_id, include_inactive=True)
    if lesson is None:
        abort(404)
    school_class = SchoolClass.query.filter_by(id=lesson.class_id).one()
    roster = attendance.roster_for_review(lesson)
    window = AttendanceWindow.query.filter_by(lesson_id=lesson.id).first()
    counts = {status: 0 for status in (*sorted(attendance.REVIEW_STATUSES), "unmarked")}
    for _, record in roster:
        counts[record.status if record is not None else "unmarked"] += 1
    response = current_app.make_response(
        render_template(
            "school_attendance_review.html",
            lesson=lesson,
            school_class=school_class,
            roster=roster,
            counts=counts,
            corrections=attendance.corrections_for_lesson(lesson),
            can_correct=lesson.status != "cancelled"
            and attendance.utcnow() >= attendance._aware(lesson.ends_at),
            manual_open=current_app.config["SCHOOL_MANUAL_ATTENDANCE_ENABLED"]
            and attendance.window_is_open(lesson, window),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.post("/school/attendance/<int:lesson_id>/review/<int:student_id>")
@login_required
@limiter.limit("30 per hour")
def correct_attendance(lesson_id: int, student_id: int):
    teacher = _teacher()
    result = attendance.apply_correction(
        teacher,
        lesson_id,
        student_id,
        current_user.id,
        request.form.get("status", ""),
        request.form.get("reason", ""),
    )
    if result in {"not_found", "student_not_found"}:
        abort(404)
    if result in {"invalid_status", "invalid_reason"}:
        abort(400)
    if result in {"too_early", "conflict"}:
        abort(409)
    if result == "updated":
        record_security_event(
            current_user, "attendance_corrected", details=f"lesson_id={lesson_id}"
        )
        flash("Attendance decision saved with its reason.", "success")
    else:
        flash("That student already has this status; no change was saved.", "error")
    return redirect(url_for("school_attendance.review_lesson", lesson_id=lesson_id))


@bp.post("/school/attendance/<int:lesson_id>/manual/<int:student_id>")
@login_required
@limiter.limit("60 per hour")
def manual_checkin(lesson_id: int, student_id: int):
    teacher = _teacher()
    if request.form.get("identity_checked") != "yes":
        abort(400)
    result = attendance.record_manual_checkin(
        teacher,
        lesson_id,
        student_id,
        current_user.id,
        request.form.get("student_number", ""),
        request.form.get("reason", ""),
    )
    if result in {"not_found", "student_not_found"}:
        abort(404)
    if result in {"wrong_number", "invalid_reason"}:
        abort(400)
    if result in {"disabled", "window_closed", "duplicate"}:
        abort(409)
    record_security_event(
        current_user, "school_manual_checkin", details=f"lesson_id={lesson_id}"
    )
    flash("Manual check-in saved for teacher review.", "success")
    return redirect(url_for("school_attendance.review_lesson", lesson_id=lesson_id))


@bp.get("/school/check-in")
@login_required
def student_lessons():
    student = _student()
    lessons = (
        ScheduledLesson.query.join(
            ClassEnrollment, ClassEnrollment.class_id == ScheduledLesson.class_id
        )
        .join(SchoolClass, SchoolClass.id == ScheduledLesson.class_id)
        .filter(
            ClassEnrollment.student_id == student.id,
            ClassEnrollment.is_active.is_(True),
            SchoolClass.is_active.is_(True),
        )
        .order_by(ScheduledLesson.starts_at.desc())
        .limit(50)
        .all()
    )
    classes = {
        item.id: item
        for item in SchoolClass.query.filter(
            SchoolClass.id.in_([lesson.class_id for lesson in lessons])
        ).all()
    }
    rows = []
    for lesson in lessons:
        window = AttendanceWindow.query.filter_by(lesson_id=lesson.id).first()
        if attendance.window_is_open(lesson, window):
            rows.append(
                {
                    "lesson": lesson,
                    "school_class": classes[lesson.class_id],
                    "checked_in": attendance.has_checked_in(lesson.id, student.id),
                }
            )
    response = current_app.make_response(
        render_template("school_checkin_list.html", rows=rows)
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.get("/school/check-in/<int:lesson_id>")
@login_required
def checkin_page(lesson_id: int):
    student = _student()
    lesson = attendance.student_lesson(student, lesson_id)
    if lesson is None:
        abort(404)
    window = AttendanceWindow.query.filter_by(lesson_id=lesson_id).first()
    school_class = SchoolClass.query.filter_by(id=lesson.class_id).one()
    response = current_app.make_response(
        render_template(
            "school_checkin.html",
            student=student,
            lesson=lesson,
            school_class=school_class,
            can_check_in=attendance.window_is_open(lesson, window)
            and not attendance.has_checked_in(lesson_id, student.id)
            and school_face_service.is_school_face_verified(student),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.post("/api/school/check-in/<int:lesson_id>/challenge")
@login_required
@limiter.limit("5 per minute")
def start_checkin(lesson_id: int):
    student = _student()
    if not school_policy_service.policy_ready() or student.biometric_opted_out:
        return fail(
            "Use the supervised non-biometric check-in with your teacher.", status=403
        )
    lesson = attendance.student_lesson(student, lesson_id)
    if lesson is None:
        abort(404)
    if not current_app.config["LIVENESS_ENABLED"]:
        return fail("Live face checks are required for attendance.", status=503)
    window = AttendanceWindow.query.filter_by(lesson_id=lesson_id).first()
    if not attendance.window_is_open(lesson, window):
        return fail("The attendance window is closed.", status=409)
    if attendance.has_checked_in(lesson_id, student.id):
        return fail("Attendance was already recorded for this lesson.", status=409)
    data = request.get_json(silent=True)
    number = data.get("student_number") if isinstance(data, dict) else None
    if not isinstance(number, str) or not hmac.compare_digest(
        number.strip(), student.student_number
    ):
        return fail("Enter your own school ID number.", status=400)
    if not school_face_service.is_school_face_verified(student):
        return fail(
            "Your face profile needs staff verification before check-in.", status=409
        )
    digest = school_face_service.profile_digest(current_user.id)
    if digest is None:
        return fail("Your face profile is unavailable.", status=409)
    _end_attempt()
    attempt = challenge_store.create_random(
        max(2, int(current_app.config["LIVENESS_CHALLENGE_COUNT"])),
        int(current_app.config["LIVENESS_TIMEOUT_SECONDS"]),
    )
    session[_ATTEMPT_KEY] = {
        "lesson_id": lesson.id,
        "window_id": window.id,
        "student_id": student.id,
        "user_id": current_user.id,
        "profile_digest": digest,
        "challenge_id": attempt.challenge_id,
    }
    return ok("Follow the live camera prompts.", state=attempt.public_state())


@bp.post("/api/school/check-in/<int:lesson_id>/frame")
@login_required
@limiter.limit("60 per minute")
def checkin_frame(lesson_id: int):
    student = _student()
    if not school_policy_service.policy_ready() or student.biometric_opted_out:
        _end_attempt()
        return fail(
            "Use the supervised non-biometric check-in with your teacher.", status=403
        )
    if not current_app.config["LIVENESS_ENABLED"]:
        _end_attempt()
        return fail("Live face checks are required for attendance.", status=503)
    lesson = attendance.student_lesson(student, lesson_id)
    if lesson is None:
        abort(404)
    context = session.get(_ATTEMPT_KEY)
    if (
        not isinstance(context, dict)
        or context.get("lesson_id") != lesson_id
        or context.get("student_id") != student.id
        or context.get("user_id") != current_user.id
    ):
        return fail("Start a new check-in attempt.", status=409)
    window = AttendanceWindow.query.filter_by(lesson_id=lesson_id).first()
    if (
        window is None
        or context.get("window_id") != window.id
        or not attendance.window_is_open(lesson, window)
    ):
        _end_attempt()
        return fail("The attendance window is closed.", status=409)
    expected_digest = context.get("profile_digest")
    digest = school_face_service.profile_digest(current_user.id)
    if (
        digest is None
        or not isinstance(expected_digest, str)
        or not hmac.compare_digest(digest, expected_digest)
        or not school_face_service.is_school_face_verified(student)
    ):
        _end_attempt()
        return fail(
            "Your verified face profile changed. Ask staff to verify it again.",
            status=409,
        )
    if attendance.has_checked_in(lesson_id, student.id):
        _end_attempt()
        return fail("Attendance was already recorded for this lesson.", status=409)
    attempt = challenge_store.get(context.get("challenge_id"))
    if attempt is None:
        _end_attempt()
        return fail("The check-in scan timed out. Start again.", status=409)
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
        logger.exception("School check-in face engine unavailable")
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
    user = school_face_service.linked_user(student)
    if (
        user is None
        or user.id != current_user.id
        or not identity_service.verify_against_user(user, sample.embedding)[0]
    ):
        _end_attempt()
        return fail(
            "The live face did not match your verified school record.", status=401
        )
    result = attendance.record_checkin(
        student.id, lesson_id, current_user.id, expected_digest
    )
    _end_attempt()
    if result != "recorded":
        return fail(
            "Check-in could not be recorded: " + result.replace("_", " ") + ".",
            status=409,
        )
    record_security_event(
        current_user, "school_attendance_checked_in", details=f"lesson_id={lesson_id}"
    )
    logger.info(
        "School attendance recorded lesson_id=%s student_id=%s", lesson_id, student.id
    )
    return ok(
        "Check-in saved for teacher review.",
        redirect=url_for("school_attendance.student_lessons"),
    )
