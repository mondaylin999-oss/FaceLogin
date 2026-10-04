"""Teacher-controlled check-in must bind a live scan to one rostered student."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import inspect

from models.face_data import FaceData
from models.school import (
    AttendanceRecord,
    AttendanceWindow,
    ClassEnrollment,
    ScheduledLesson,
    SchoolClass,
    SchoolFaceVerification,
    Student,
    Teacher,
)
from services import school_face_service
from tests.conftest import FakeFace, centered_bbox, make_embedding, make_frame

PASSWORD = "Str0ngPass!1"
ROOT = Path(__file__).resolve().parents[1]


def _setup(app, db, client, make_user, detector):
    app.config.update(
        SCHOOL_ENROLLMENT_ENABLED=True,
        SCHOOL_ATTENDANCE_ENABLED=True,
        SCHOOL_ATTENDANCE_REVIEW_ENABLED=True,
        SCHOOL_SAFEGUARDS_ENABLED=True,
        SCHOOL_BIOMETRIC_APPROVED=True,
        SCHOOL_PILOT_APPROVED=True,
        SCHOOL_PILOT_REPORT_REFERENCE="synthetic-pilot-test",
        SCHOOL_PILOT_REVIEW_BY="2099-12-31",
        SCHOOL_BIOMETRIC_APPROVAL_REFERENCE="school-board-2026",
        SCHOOL_PRIVACY_ASSESSMENT_REFERENCE="assessment-2026",
        SCHOOL_BIOMETRIC_JURISDICTION="test-location",
        SCHOOL_BIOMETRIC_RETENTION_DAYS=365,
        SCHOOL_MANUAL_ATTENDANCE_ENABLED=True,
        LIVENESS_ENABLED=True,
    )
    teacher_user = make_user("attendance-teacher", PASSWORD)
    student_user = make_user("attendance-student", PASSWORD)
    teacher = Teacher(
        employee_number="AT-1", display_name="Teacher", user_id=teacher_user.id
    )
    student = Student(
        student_number="AS-1", display_name="Student", user_id=student_user.id
    )
    db.session.add_all([teacher, student])
    db.session.flush()
    school_class = SchoolClass(
        code="AT-MATH", title="Math", term="2026-A", teacher_id=teacher.id
    )
    db.session.add(school_class)
    db.session.flush()
    db.session.add(ClassEnrollment(class_id=school_class.id, student_id=student.id))
    now = datetime.now(timezone.utc)
    lesson = ScheduledLesson(
        class_id=school_class.id,
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(minutes=45),
    )
    face = FaceData(user_id=student_user.id, sample_index=0, is_active=True)
    face.set_embedding(make_embedding(11))
    db.session.add_all([lesson, face])
    db.session.commit()
    db.session.add(
        SchoolFaceVerification(
            student_id=student.id,
            teacher_id=teacher.id,
            user_id=student_user.id,
            profile_digest=school_face_service.profile_digest(student_user.id),
        )
    )
    db.session.commit()
    assert (
        client.post(
            "/login", data={"username": teacher_user.username, "password": PASSWORD}
        ).status_code
        == 302
    )
    detector.set_default([FakeFace(make_embedding(11), centered_bbox(), pose_yaw=0)])
    return SimpleNamespace(
        teacher=teacher,
        teacher_user=teacher_user,
        student=student,
        student_user=student_user,
        school_class=school_class,
        lesson=lesson,
        face=face,
    )


def _as_student(client, setup):
    assert client.post("/logout").status_code == 302
    assert (
        client.post(
            "/login",
            data={"username": setup.student_user.username, "password": PASSWORD},
        ).status_code
        == 302
    )


def _open(client, setup):
    return client.post(f"/school/attendance/{setup.lesson.id}/open")


def _start(client, setup, number="AS-1"):
    return client.post(
        f"/api/school/check-in/{setup.lesson.id}/challenge",
        json={"student_number": number},
    )


def _finish(client, setup, detector, seed=11):
    start = _start(client, setup)
    assert start.status_code == 200, start.get_json()
    state = start.get_json()["state"]
    frame_url = f"/api/school/check-in/{setup.lesson.id}/frame"
    while not state["complete"]:
        yaw = {"left": 30.0, "right": -30.0, "center": 0.0}[state["action"]]
        detector.push(
            [
                FakeFace(
                    make_embedding(seed),
                    centered_bbox(),
                    pose_yaw=yaw,
                    yaw_ratio=yaw / 150,
                )
            ]
        )
        response = client.post(frame_url, json={"image": make_frame()})
        if response.status_code != 200 or "redirect" in response.get_json():
            return response
        state = response.get_json()["state"]
    raise AssertionError("check-in did not finish")


def test_attendance_window_schema_is_in_all_install_paths(db):
    assert "attendance_windows" in inspect(db.engine).get_table_names()
    for path in (
        ROOT / "database" / "schema.sql",
        ROOT / "database" / "migrate_existing.sql",
        ROOT / "supabase" / "migrations" / "20261003200000_add_attendance_windows.sql",
    ):
        sql = path.read_text(encoding="utf-8")
        assert "CREATE TABLE IF NOT EXISTS" in sql and "attendance_windows" in sql
        assert "ck_attendance_window_order" in sql
    migration = (
        ROOT / "supabase" / "migrations" / "20261003200000_add_attendance_windows.sql"
    ).read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in migration
    assert "FROM PUBLIC, anon, authenticated" in migration


def test_feature_is_off_by_default(app, db, client, make_user, detector):
    setup = _setup(app, db, client, make_user, detector)
    app.config["SCHOOL_ATTENDANCE_ENABLED"] = False
    assert client.get("/school/attendance").status_code == 404
    assert _open(client, setup).status_code == 404
    _as_student(client, setup)
    assert _start(client, setup).status_code == 404


def test_teacher_cannot_open_before_or_after_lesson(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    setup.lesson.starts_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    setup.lesson.ends_at = setup.lesson.starts_at + timedelta(minutes=40)
    db.session.commit()
    assert _open(client, setup).status_code == 302
    assert AttendanceWindow.query.count() == 0
    setup.lesson.starts_at = datetime.now(timezone.utc) - timedelta(hours=2)
    setup.lesson.ends_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.session.commit()
    assert _open(client, setup).status_code == 302
    assert AttendanceWindow.query.count() == 0


def test_teacher_opens_once_and_student_checks_in_only_once(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    assert client.get("/school/attendance").status_code == 200
    assert _open(client, setup).status_code == 302
    assert AttendanceWindow.query.count() == 1
    assert _open(client, setup).status_code == 302
    assert AttendanceWindow.query.count() == 1
    _as_student(client, setup)
    assert client.get("/school/check-in").status_code == 200
    assert _start(client, setup, "someone-else").status_code == 400
    result = _finish(client, setup, detector)
    assert result.status_code == 200, result.get_json()
    assert result.get_json()["redirect"] == "/school/check-in"
    record = AttendanceRecord.query.one()
    assert record.lesson_id == setup.lesson.id
    assert record.student_id == setup.student.id
    assert record.recorded_by_user_id == setup.student_user.id
    assert record.status == "needs_review"
    assert _start(client, setup).status_code == 409
    assert AttendanceRecord.query.count() == 1


def test_teacher_can_close_window_early_but_not_reopen_it(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    assert _open(client, setup).status_code == 302
    assert client.post(f"/school/attendance/{setup.lesson.id}/close").status_code == 302
    assert AttendanceWindow.query.one().closed_at is not None
    assert _open(client, setup).status_code == 302
    assert AttendanceWindow.query.count() == 1
    _as_student(client, setup)
    assert _start(client, setup).status_code == 409


def test_wrong_face_cannot_mark_attendance(app, db, client, make_user, detector):
    setup = _setup(app, db, client, make_user, detector)
    _open(client, setup)
    _as_student(client, setup)
    result = _finish(client, setup, detector, seed=99)
    assert result.status_code == 401
    assert AttendanceRecord.query.count() == 0


def test_closed_window_or_changed_profile_cannot_mark_attendance(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    _open(client, setup)
    _as_student(client, setup)
    assert _start(client, setup).status_code == 200
    window = AttendanceWindow.query.one()
    window.closed_at = datetime.now(timezone.utc)
    db.session.commit()
    assert (
        client.post(
            f"/api/school/check-in/{setup.lesson.id}/frame",
            json={"image": make_frame()},
        ).status_code
        == 409
    )
    assert AttendanceRecord.query.count() == 0
    window.closed_at = None
    window.opens_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    window.closes_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.session.commit()
    assert _start(client, setup).status_code == 409
    window.closes_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    setup.face.is_active = False
    replacement = FaceData(
        user_id=setup.student_user.id, sample_index=0, is_active=True
    )
    replacement.set_embedding(make_embedding(12))
    db.session.add(replacement)
    db.session.commit()
    assert _start(client, setup).status_code == 409
    assert AttendanceRecord.query.count() == 0


def test_membership_and_teacher_scope_are_enforced(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    other_teacher_user = make_user("other-attendance-teacher", PASSWORD)
    other_teacher = Teacher(
        employee_number="AT-2",
        display_name="Other Teacher",
        user_id=other_teacher_user.id,
    )
    db.session.add(other_teacher)
    db.session.commit()
    _as_student(client, setup)
    assert _open(client, setup).status_code == 403
    setup.school_class.is_active = False
    db.session.commit()
    assert _start(client, setup).status_code == 404
    assert AttendanceRecord.query.count() == 0
    assert client.post("/logout").status_code == 302
    assert (
        client.post(
            "/login",
            data={"username": other_teacher_user.username, "password": PASSWORD},
        ).status_code
        == 302
    )
    assert _open(client, setup).status_code == 404
    assert AttendanceWindow.query.count() == 0
