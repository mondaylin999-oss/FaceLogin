"""Teacher-controlled windows and 1:1 student attendance checks."""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError

from extensions import db
from models.school import (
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


def teacher_lesson(teacher: Teacher, lesson_id: int) -> ScheduledLesson | None:
    return (
        ScheduledLesson.query.join(
            SchoolClass, SchoolClass.id == ScheduledLesson.class_id
        )
        .filter(
            ScheduledLesson.id == lesson_id,
            SchoolClass.teacher_id == teacher.id,
            SchoolClass.is_active.is_(True),
        )
        .one_or_none()
    )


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
                    status="present",
                    recorded_by_user_id=user_id,
                )
            )
    except IntegrityError:
        return "duplicate"
    return "recorded"
