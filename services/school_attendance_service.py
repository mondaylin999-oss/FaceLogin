"""Teacher-controlled windows and 1:1 student attendance checks."""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from flask import current_app

from extensions import db
from models.school import (
    AttendanceCorrection,
    AttendanceRecord,
    AttendanceWindow,
    ClassEnrollment,
    ScheduledLesson,
    SchoolClass,
    Student,
    Teacher,
)
from services import school_face_service
from utils.transactions import transactional


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def teacher_lesson(
    teacher: Teacher, lesson_id: int, *, include_inactive: bool = False
) -> ScheduledLesson | None:
    query = ScheduledLesson.query.join(
        SchoolClass, SchoolClass.id == ScheduledLesson.class_id
    ).filter(
        ScheduledLesson.id == lesson_id,
        SchoolClass.teacher_id == teacher.id,
    )
    if not include_inactive:
        query = query.filter(SchoolClass.is_active.is_(True))
    return query.one_or_none()


def student_for_user(user) -> Student | None:
    return Student.query.filter_by(user_id=user.id, is_active=True).one_or_none()


def student_lesson(student: Student, lesson_id: int) -> ScheduledLesson | None:
    return (
        ScheduledLesson.query.join(
            ClassEnrollment, ClassEnrollment.class_id == ScheduledLesson.class_id
        )
        .join(SchoolClass, SchoolClass.id == ScheduledLesson.class_id)
        .filter(
            ScheduledLesson.id == lesson_id,
            ClassEnrollment.student_id == student.id,
            ClassEnrollment.is_active.is_(True),
            SchoolClass.is_active.is_(True),
        )
        .one_or_none()
    )


def window_is_open(
    lesson: ScheduledLesson, window: AttendanceWindow | None, now=None
) -> bool:
    now = utcnow() if now is None else now
    return bool(
        window is not None
        and lesson.status == "scheduled"
        and window.closed_at is None
        and _aware(lesson.starts_at) <= now < _aware(lesson.ends_at)
        and _aware(window.opens_at) <= now < _aware(window.closes_at)
    )


def open_window(teacher: Teacher, lesson_id: int, user_id: int, minutes: int) -> str:
    lesson = teacher_lesson(teacher, lesson_id)
    if lesson is None:
        return "not_found"
    now = utcnow()
    if lesson.status != "scheduled" or not (
        _aware(lesson.starts_at) <= now < _aware(lesson.ends_at)
    ):
        return "outside_lesson"
    if AttendanceWindow.query.filter_by(lesson_id=lesson.id).first() is not None:
        return "already_opened"
    closes_at = min(now + timedelta(minutes=minutes), _aware(lesson.ends_at))
    if closes_at <= now:
        return "outside_lesson"
    try:
        with transactional("opening attendance window"):
            db.session.add(
                AttendanceWindow(
                    lesson_id=lesson.id,
                    opened_by_user_id=user_id,
                    opens_at=now,
                    closes_at=closes_at,
                )
            )
    except IntegrityError:
        return "already_opened"
    return "opened"


def close_window(teacher: Teacher, lesson_id: int) -> str:
    lesson = teacher_lesson(teacher, lesson_id)
    if lesson is None:
        return "not_found"
    window = AttendanceWindow.query.filter_by(lesson_id=lesson.id).first()
    if window is None or window.closed_at is not None:
        return "not_open"
    with transactional("closing attendance window"):
        window.closed_at = utcnow()
    return "closed"


def has_checked_in(lesson_id: int, student_id: int) -> bool:
    return (
        AttendanceRecord.query.filter_by(
            lesson_id=lesson_id, student_id=student_id
        ).first()
        is not None
    )


def record_checkin(
    student_id: int, lesson_id: int, user_id: int, expected_digest: str
) -> str:
    """Recheck every authorization at commit; unique constraint wins concurrent races."""
    student = db.session.get(Student, student_id)
    if student is None or not student.is_active or student.user_id != user_id:
        return "not_allowed"
    lesson = student_lesson(student, lesson_id)
    if lesson is None:
        return "not_allowed"
    window = (
        AttendanceWindow.query.filter_by(lesson_id=lesson_id).with_for_update().first()
    )
    if not window_is_open(lesson, window):
        return "window_closed"
    digest = school_face_service.profile_digest(user_id)
    if (
        digest is None
        or not hmac.compare_digest(digest, expected_digest)
        or not school_face_service.is_school_face_verified(student)
    ):
        return "profile_changed"
    if has_checked_in(lesson_id, student_id):
        return "duplicate"
    try:
        with transactional("recording student attendance"):
            db.session.add(
                AttendanceRecord(
                    class_id=lesson.class_id,
                    lesson_id=lesson.id,
                    student_id=student.id,
                    status="needs_review",
                    recorded_by_user_id=user_id,
                )
            )
    except IntegrityError:
        return "duplicate"
    return "recorded"


def record_manual_checkin(
    teacher: Teacher,
    lesson_id: int,
    student_id: int,
    actor_user_id: int,
    claimed_number: str,
    reason: str,
) -> str:
    """Equal-status staff-observed alternative to a face scan."""
    if not current_app.config["SCHOOL_MANUAL_ATTENDANCE_ENABLED"]:
        return "disabled"
    if not teacher.is_active or teacher.user_id != actor_user_id:
        return "not_found"
    reason = reason.strip()
    if not 10 <= len(reason) <= 480:
        return "invalid_reason"
    lesson = teacher_lesson(teacher, lesson_id)
    if lesson is None:
        return "not_found"
    student = (
        Student.query.join(ClassEnrollment, ClassEnrollment.student_id == Student.id)
        .filter(
            Student.id == student_id,
            Student.is_active.is_(True),
            ClassEnrollment.class_id == lesson.class_id,
            ClassEnrollment.is_active.is_(True),
        )
        .first()
    )
    if student is None:
        return "student_not_found"
    if not isinstance(claimed_number, str) or not hmac.compare_digest(
        claimed_number.strip(), student.student_number
    ):
        return "wrong_number"
    window = (
        AttendanceWindow.query.filter_by(lesson_id=lesson.id).with_for_update().first()
    )
    if not window_is_open(lesson, window):
        return "window_closed"
    if has_checked_in(lesson.id, student.id):
        return "duplicate"
    try:
        with transactional("recording supervised manual check-in"):
            record = AttendanceRecord(
                class_id=lesson.class_id,
                lesson_id=lesson.id,
                student_id=student.id,
                status="needs_review",
                recorded_by_user_id=actor_user_id,
            )
            db.session.add(record)
            db.session.flush()
            db.session.add(
                AttendanceCorrection(
                    attendance_record_id=record.id,
                    teacher_id=teacher.id,
                    actor_user_id=actor_user_id,
                    previous_status=None,
                    new_status="needs_review",
                    reason="Manual check-in: " + reason,
                )
            )
    except IntegrityError:
        return "duplicate"
    return "recorded"


REVIEW_STATUSES = frozenset({"present", "late", "absent", "excused", "needs_review"})


def roster_for_review(lesson: ScheduledLesson):
    """Include historical enrollments, even if later deactivated."""
    records = {
        record.student_id: record
        for record in AttendanceRecord.query.filter_by(lesson_id=lesson.id).all()
    }
    enrollments = ClassEnrollment.query.filter_by(class_id=lesson.class_id).all()
    student_ids = [
        enrollment.student_id
        for enrollment in enrollments
        if _aware(enrollment.enrolled_at) <= _aware(lesson.ends_at)
        or enrollment.student_id in records
    ]
    students = (
        Student.query.filter(Student.id.in_(student_ids))
        .order_by(Student.student_number)
        .all()
    )
    return [(student, records.get(student.id)) for student in students]


def corrections_for_lesson(lesson: ScheduledLesson):
    return (
        db.session.query(AttendanceCorrection, Student, Teacher)
        .join(
            AttendanceRecord,
            AttendanceRecord.id == AttendanceCorrection.attendance_record_id,
        )
        .join(Student, Student.id == AttendanceRecord.student_id)
        .outerjoin(Teacher, Teacher.id == AttendanceCorrection.teacher_id)
        .filter(AttendanceRecord.lesson_id == lesson.id)
        .order_by(
            AttendanceCorrection.created_at.desc(), AttendanceCorrection.id.desc()
        )
        .all()
    )


def apply_correction(
    teacher: Teacher,
    lesson_id: int,
    student_id: int,
    actor_user_id: int,
    new_status: str,
    reason: str,
) -> str:
    """Persist the decision and immutable explanation in one transaction."""
    if not teacher.is_active or teacher.user_id != actor_user_id:
        return "not_found"
    if new_status not in REVIEW_STATUSES:
        return "invalid_status"
    reason = reason.strip()
    if not 10 <= len(reason) <= 500:
        return "invalid_reason"
    lesson = teacher_lesson(teacher, lesson_id, include_inactive=True)
    if lesson is None:
        return "not_found"
    if lesson.status == "cancelled" or utcnow() < _aware(lesson.ends_at):
        return "too_early"
    enrolled = ClassEnrollment.query.filter_by(
        class_id=lesson.class_id, student_id=student_id
    ).first()
    if enrolled is None or (
        _aware(enrolled.enrolled_at) > _aware(lesson.ends_at)
        and not has_checked_in(lesson.id, student_id)
    ):
        return "student_not_found"
    record = (
        AttendanceRecord.query.filter_by(lesson_id=lesson_id, student_id=student_id)
        .with_for_update()
        .first()
    )
    previous_status = record.status if record is not None else None
    if previous_status == new_status:
        return "no_change"
    try:
        with transactional("correcting school attendance"):
            if record is None:
                record = AttendanceRecord(
                    class_id=lesson.class_id,
                    lesson_id=lesson.id,
                    student_id=student_id,
                    status=new_status,
                    recorded_by_user_id=actor_user_id,
                )
                db.session.add(record)
                db.session.flush()
            else:
                record.status = new_status
            db.session.add(
                AttendanceCorrection(
                    attendance_record_id=record.id,
                    teacher_id=teacher.id,
                    actor_user_id=actor_user_id,
                    previous_status=previous_status,
                    new_status=new_status,
                    reason=reason,
                )
            )
    except IntegrityError:
        return "conflict"
    return "updated"
