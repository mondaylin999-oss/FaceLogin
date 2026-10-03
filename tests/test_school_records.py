"""School records enforce one attendance row per enrolled pupil and lesson."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from models.school import (
    AttendanceRecord,
    ClassEnrollment,
    ScheduledLesson,
    SchoolClass,
    Student,
    Teacher,
)
from models.user import User

ROOT = Path(__file__).resolve().parents[1]


def _enable_sqlite_foreign_keys(db):
    if db.engine.dialect.name == "sqlite":
        db.session.execute(text("PRAGMA foreign_keys=ON"))


def _school_fixture(db):
    _enable_sqlite_foreign_keys(db)
    teacher_account = User(username="school-teacher", password_hash="test-hash")
    student_account = User(username="school-student", password_hash="test-hash")
    db.session.add_all([teacher_account, student_account])
    db.session.flush()
    teacher = Teacher(
        employee_number="T-001", display_name="Teacher One", user_id=teacher_account.id
    )
    student = Student(
        student_number="S-001", display_name="Student One", user_id=student_account.id
    )
    db.session.add_all([teacher, student])
    db.session.flush()
    school_class = SchoolClass(
        code="MATH-1", title="Mathematics", term="2026-A", teacher_id=teacher.id
    )
    db.session.add(school_class)
    db.session.flush()
    enrollment = ClassEnrollment(class_id=school_class.id, student_id=student.id)
    start = datetime(2026, 10, 5, 8, 0, tzinfo=timezone.utc)
    lesson = ScheduledLesson(
        class_id=school_class.id, starts_at=start, ends_at=start + timedelta(hours=1)
    )
    db.session.add_all([enrollment, lesson])
    db.session.commit()
    return teacher_account, student_account, teacher, student, school_class, lesson


def test_school_tables_are_registered_and_roster_is_separate_from_login(db):
    expected = {
        "students",
        "teachers",
        "school_classes",
        "class_enrollments",
        "scheduled_lessons",
        "attendance_records",
    }
    assert expected <= set(inspect(db.engine).get_table_names())
    _, student_account, _, student, _, lesson = _school_fixture(db)
    assert student.user_id == student_account.id
    assert lesson.status == "scheduled"
    assert AttendanceRecord.query.count() == 0  # login is not attendance


def test_every_database_install_path_contains_school_tables_and_constraints():
    names = (
        "students",
        "teachers",
        "school_classes",
        "class_enrollments",
        "scheduled_lessons",
        "attendance_records",
    )
    for path in (
        ROOT / "database" / "schema.sql",
        ROOT / "database" / "migrate_existing.sql",
        ROOT
        / "supabase"
        / "migrations"
        / "20261003120000_add_school_attendance_records.sql",
    ):
        sql = path.read_text(encoding="utf-8")
        for name in names:
            assert re.search(rf"CREATE TABLE IF NOT EXISTS (?:public\.)?{name}\b", sql)
        assert "uq_attendance_lesson_student" in sql
        assert "fk_attendance_enrollment" in sql
        assert "fk_attendance_lesson_class" in sql
    supabase_sql = (
        ROOT
        / "supabase"
        / "migrations"
        / "20261003120000_add_school_attendance_records.sql"
    ).read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in supabase_sql
    assert "FROM PUBLIC, anon, authenticated" in supabase_sql


def test_one_attendance_record_per_student_per_lesson(db):
    teacher_account, _, _, student, school_class, lesson = _school_fixture(db)
    db.session.add(
        AttendanceRecord(
            class_id=school_class.id,
            lesson_id=lesson.id,
            student_id=student.id,
            status="present",
            recorded_by_user_id=teacher_account.id,
        )
    )
    db.session.commit()
    db.session.add(
        AttendanceRecord(
            class_id=school_class.id,
            lesson_id=lesson.id,
            student_id=student.id,
            status="late",
        )
    )
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    assert AttendanceRecord.query.one().status == "present"


def test_attendance_requires_matching_class_enrollment(db):
    _, _, teacher, student, _, _ = _school_fixture(db)
    other_class = SchoolClass(
        code="SCI-1", title="Science", term="2026-A", teacher_id=teacher.id
    )
    db.session.add(other_class)
    db.session.flush()
    start = datetime(2026, 10, 6, 8, 0, tzinfo=timezone.utc)
    lesson = ScheduledLesson(
        class_id=other_class.id, starts_at=start, ends_at=start + timedelta(hours=1)
    )
    db.session.add(lesson)
    db.session.commit()
    db.session.add(
        AttendanceRecord(
            class_id=other_class.id,
            lesson_id=lesson.id,
            student_id=student.id,
            status="present",
        )
    )
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_lesson_and_attendance_values_are_constrained(db):
    _, _, _, student, school_class, lesson = _school_fixture(db)
    db.session.add(
        AttendanceRecord(
            class_id=school_class.id,
            lesson_id=lesson.id,
            student_id=student.id,
            status="unverified",
        )
    )
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    db.session.add(
        ScheduledLesson(
            class_id=school_class.id,
            starts_at=lesson.ends_at + timedelta(hours=1),
            ends_at=lesson.ends_at,
        )
    )
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_school_identity_survives_deletion_of_linked_login_account(db):
    _, student_account, _, student, _, _ = _school_fixture(db)
    student_id = student.id
    db.session.delete(student_account)
    db.session.commit()
    db.session.expire_all()
    remaining = db.session.get(Student, student_id)
    assert remaining is not None
    assert remaining.user_id is None
