"""School roster and lesson attendance records, separate from login history.

These tables contain no face images or embeddings. A school identity may be
linked to a login account, but removing that account does not erase the
school's attendance history.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Mapped

from extensions import db


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Student(db.Model):
    __tablename__ = "students"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    student_number: Mapped[str] = db.Column(db.String(64), nullable=False, unique=True)
    display_name: Mapped[str] = db.Column(db.String(120), nullable=False)
    user_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), unique=True
    )
    is_active: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )
    biometric_opted_out: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=False, server_default=db.false()
    )
    biometric_opted_out_at: Mapped[datetime | None] = db.Column(
        db.DateTime(timezone=True)
    )
    created_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )


class Teacher(db.Model):
    __tablename__ = "teachers"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    employee_number: Mapped[str] = db.Column(db.String(64), nullable=False, unique=True)
    display_name: Mapped[str] = db.Column(db.String(120), nullable=False)
    user_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), unique=True
    )
    is_active: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )
    created_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )


class SchoolClass(db.Model):
    __tablename__ = "school_classes"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    code: Mapped[str] = db.Column(db.String(32), nullable=False)
    title: Mapped[str] = db.Column(db.String(120), nullable=False)
    term: Mapped[str] = db.Column(db.String(64), nullable=False)
    teacher_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("teachers.id"), nullable=False, index=True
    )
    is_active: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )

    __table_args__ = (db.UniqueConstraint("code", "term", name="uq_class_code_term"),)


class ClassEnrollment(db.Model):
    __tablename__ = "class_enrollments"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    class_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("school_classes.id"), nullable=False, index=True
    )
    student_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("students.id"), nullable=False, index=True
    )
    is_active: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )
    enrolled_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )

    __table_args__ = (
        db.UniqueConstraint(
            "student_id", "class_id", name="uq_enrollment_student_class"
        ),
    )


class ScheduledLesson(db.Model):
    __tablename__ = "scheduled_lessons"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    class_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("school_classes.id"), nullable=False, index=True
    )
    starts_at: Mapped[datetime] = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = db.Column(db.DateTime(timezone=True), nullable=False)
    status: Mapped[str] = db.Column(
        db.String(16), nullable=False, default="scheduled", server_default="scheduled"
    )

    __table_args__ = (
        db.UniqueConstraint("id", "class_id", name="uq_lesson_id_class"),
        db.UniqueConstraint("class_id", "starts_at", name="uq_lesson_class_start"),
        db.CheckConstraint("ends_at > starts_at", name="ck_lesson_time_order"),
        db.CheckConstraint(
            "status IN ('scheduled', 'cancelled', 'completed')",
            name="ck_lesson_status",
        ),
    )


class AttendanceRecord(db.Model):
    __tablename__ = "attendance_records"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    class_id: Mapped[int] = db.Column(db.Integer, nullable=False)
    lesson_id: Mapped[int] = db.Column(db.Integer, nullable=False)
    student_id: Mapped[int] = db.Column(db.Integer, nullable=False)
    status: Mapped[str] = db.Column(db.String(16), nullable=False)
    recorded_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )
    recorded_by_user_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["lesson_id", "class_id"],
            ["scheduled_lessons.id", "scheduled_lessons.class_id"],
            name="fk_attendance_lesson_class",
        ),
        db.ForeignKeyConstraint(
            ["student_id", "class_id"],
            ["class_enrollments.student_id", "class_enrollments.class_id"],
            name="fk_attendance_enrollment",
        ),
        db.UniqueConstraint(
            "lesson_id", "student_id", name="uq_attendance_lesson_student"
        ),
        db.CheckConstraint(
            "status IN ('present', 'late', 'absent', 'excused', 'needs_review')",
            name="ck_attendance_status",
        ),
        db.Index("ix_attendance_class_lesson", "class_id", "lesson_id"),
    )


class AttendanceWindow(db.Model):
    """A teacher-opened, time-limited check-in period for one lesson."""

    __tablename__ = "attendance_windows"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    lesson_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("scheduled_lessons.id"), nullable=False, unique=True
    )
    opened_by_user_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL")
    )
    opens_at: Mapped[datetime] = db.Column(db.DateTime(timezone=True), nullable=False)
    closes_at: Mapped[datetime] = db.Column(db.DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        db.CheckConstraint("closes_at > opens_at", name="ck_attendance_window_order"),
    )


class AttendanceCorrection(db.Model):
    """Append-only explanation for each staff attendance decision."""

    __tablename__ = "attendance_corrections"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    attendance_record_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("attendance_records.id"), nullable=False, index=True
    )
    teacher_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("teachers.id"), index=True
    )
    actor_user_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL")
    )
    previous_status: Mapped[str | None] = db.Column(db.String(16))
    new_status: Mapped[str] = db.Column(db.String(16), nullable=False)
    reason: Mapped[str] = db.Column(db.String(500), nullable=False)
    created_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )

    __table_args__ = (
        db.CheckConstraint(
            "new_status IN ('present', 'late', 'absent', 'excused', 'needs_review')",
            name="ck_attendance_correction_status",
        ),
        db.CheckConstraint(
            "length(trim(reason)) >= 10", name="ck_attendance_correction_reason"
        ),
    )


class SchoolFaceVerification(db.Model):
    """Append-only record of a staff-observed, live profile check."""

    __tablename__ = "school_face_verifications"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    student_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("students.id"), nullable=False, index=True
    )
    teacher_id: Mapped[int] = db.Column(
        db.Integer, db.ForeignKey("teachers.id"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL")
    )
    profile_digest: Mapped[str] = db.Column(db.String(64), nullable=False)
    verified_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )
