"""Only assigned staff can finalize attendance, with a durable reason trail."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import inspect

from models.school import (
    AttendanceCorrection,
    AttendanceRecord,
    ClassEnrollment,
    Student,
    Teacher,
)
from tests.test_school_attendance import PASSWORD, _as_student, _finish, _open, _setup

ROOT = Path(__file__).resolve().parents[1]


def _review_url(setup, student_id=None):
    base = f"/school/attendance/{setup.lesson.id}/review"
    return base if student_id is None else f"{base}/{student_id}"


def _end_lesson(db, setup):
    ClassEnrollment.query.filter_by(
        class_id=setup.school_class.id, student_id=setup.student.id
    ).one().enrolled_at = setup.lesson.starts_at
    setup.lesson.ends_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.session.commit()


def _correct(client, setup, student_id, status, reason):
    return client.post(
        _review_url(setup, student_id),
        data={"status": status, "reason": reason},
    )


def test_review_schema_and_migration_are_present(db):
    assert "attendance_corrections" in inspect(db.engine).get_table_names()
    for path in (
        ROOT / "database" / "schema.sql",
        ROOT / "database" / "migrate_existing.sql",
        ROOT / "supabase" / "migrations" / "20261004120000_add_attendance_review.sql",
    ):
        sql = path.read_text(encoding="utf-8")
        assert "attendance_corrections" in sql
        assert "needs_review" in sql
        assert "ck_attendance_correction_reason" in sql
    migration = (
        ROOT / "supabase" / "migrations" / "20261004120000_add_attendance_review.sql"
    ).read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in migration
    assert "FROM PUBLIC, anon, authenticated" in migration
    assert "System migration: student face check-in needs teacher review." in migration


def test_review_requires_migration_flag(app, db, client, make_user, detector):
    setup = _setup(app, db, client, make_user, detector)
    app.config["SCHOOL_ATTENDANCE_REVIEW_ENABLED"] = False
    assert client.get(_review_url(setup)).status_code == 404
    assert _open(client, setup).status_code == 404


def test_scan_is_provisional_then_teacher_decision_has_reason_and_audit(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    assert _open(client, setup).status_code == 302
    _as_student(client, setup)
    result = _finish(client, setup, detector)
    assert result.status_code == 200
    assert AttendanceRecord.query.one().status == "needs_review"
    assert AttendanceCorrection.query.count() == 0
    assert client.get(_review_url(setup)).status_code == 403
    assert client.post("/logout").status_code == 302
    assert (
        client.post(
            "/login",
            data={"username": setup.teacher_user.username, "password": PASSWORD},
        ).status_code
        == 302
    )
    page = client.get(_review_url(setup))
    assert page.status_code == 200
    assert "Needs review: 1" in page.get_data(as_text=True)
    assert (
        _correct(
            client, setup, setup.student.id, "present", "Observed in class throughout"
        ).status_code
        == 409
    )
    _end_lesson(db, setup)
    assert (
        _correct(
            client, setup, setup.student.id, "present", "Observed in class throughout"
        ).status_code
        == 302
    )
    assert AttendanceRecord.query.one().status == "present"
    audit = AttendanceCorrection.query.one()
    assert audit.previous_status == "needs_review"
    assert audit.new_status == "present"
    assert audit.reason == "Observed in class throughout"
    assert audit.teacher_id == setup.teacher.id
    assert audit.actor_user_id == setup.teacher_user.id
    assert "Observed in class throughout" in client.get(_review_url(setup)).get_data(
        as_text=True
    )
    assert (
        _correct(
            client, setup, setup.student.id, "late", "Arrived after class began"
        ).status_code
        == 302
    )
    assert AttendanceRecord.query.one().status == "late"
    assert AttendanceCorrection.query.count() == 2
    assert (
        AttendanceCorrection.query.order_by(AttendanceCorrection.id.desc())
        .first()
        .previous_status
        == "present"
    )


def test_teacher_can_mark_no_checkin_absent_with_reason(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    _end_lesson(db, setup)
    page = client.get(_review_url(setup))
    assert "Unmarked: 1" in page.get_data(as_text=True)
    assert (
        _correct(
            client, setup, setup.student.id, "absent", "Not observed during this lesson"
        ).status_code
        == 302
    )
    record = AttendanceRecord.query.one()
    assert record.status == "absent"
    assert record.recorded_by_user_id == setup.teacher_user.id
    audit = AttendanceCorrection.query.one()
    assert audit.previous_status is None
    assert audit.new_status == "absent"
    assert (
        _correct(
            client, setup, setup.student.id, "absent", "Duplicate decision explanation"
        ).status_code
        == 302
    )
    assert AttendanceCorrection.query.count() == 1


def test_bad_reason_status_and_nonmember_are_rejected(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    _end_lesson(db, setup)
    assert (
        _correct(client, setup, setup.student.id, "absent", "short").status_code == 400
    )
    assert (
        _correct(
            client, setup, setup.student.id, "invalid", "Valid explanation text"
        ).status_code
        == 400
    )
    outsider = Student(student_number="AS-OTHER", display_name="Outsider")
    db.session.add(outsider)
    db.session.commit()
    assert (
        _correct(
            client, setup, outsider.id, "absent", "Valid explanation text"
        ).status_code
        == 404
    )
    assert AttendanceRecord.query.count() == 0
    assert AttendanceCorrection.query.count() == 0


def test_other_teacher_cannot_read_or_change_review(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    stranger_user = make_user("review-stranger", PASSWORD)
    db.session.add(
        Teacher(
            employee_number="AT-OTHER", display_name="Other", user_id=stranger_user.id
        )
    )
    db.session.commit()
    _end_lesson(db, setup)
    assert client.post("/logout").status_code == 302
    assert (
        client.post(
            "/login", data={"username": stranger_user.username, "password": PASSWORD}
        ).status_code
        == 302
    )
    assert client.get(_review_url(setup)).status_code == 404
    assert (
        _correct(
            client, setup, setup.student.id, "absent", "Not in this classroom"
        ).status_code
        == 404
    )
    assert AttendanceRecord.query.count() == 0


def test_assigned_teacher_can_review_after_class_is_deactivated(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    _end_lesson(db, setup)
    setup.school_class.is_active = False
    db.session.commit()
    assert client.get(_review_url(setup)).status_code == 200
    assert (
        _correct(
            client, setup, setup.student.id, "absent", "Not seen during the lesson"
        ).status_code
        == 302
    )
    assert AttendanceRecord.query.one().status == "absent"
