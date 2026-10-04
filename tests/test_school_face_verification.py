"""Only roster-authorized staff can attest a live, unchanged student face."""

from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import inspect

from models.face_data import FaceData
from models.school import (
    ClassEnrollment,
    SchoolClass,
    SchoolFaceVerification,
    Student,
    Teacher,
)
from services import school_face_service
from tests.conftest import FakeFace, centered_bbox, make_embedding, make_frame

PASSWORD = "Str0ngPass!1"
ROOT = Path(__file__).resolve().parents[1]


def test_verification_schema_is_present_in_all_install_paths(db):
    assert "school_face_verifications" in inspect(db.engine).get_table_names()
    for path in (
        ROOT / "database" / "schema.sql",
        ROOT / "database" / "migrate_existing.sql",
        ROOT
        / "supabase"
        / "migrations"
        / "20261003183000_add_school_face_verifications.sql",
    ):
        sql = path.read_text(encoding="utf-8")
        assert "CREATE TABLE IF NOT EXISTS" in sql
        assert "school_face_verifications" in sql
        assert "profile_digest" in sql
    supabase_sql = (
        ROOT
        / "supabase"
        / "migrations"
        / "20261003183000_add_school_face_verifications.sql"
    ).read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in supabase_sql
    assert "FROM PUBLIC, anon, authenticated" in supabase_sql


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
    teacher_user = make_user("staff-member", PASSWORD)
    student_user = make_user("pupil", PASSWORD)
    teacher = Teacher(
        employee_number="STAFF-1", display_name="Staff Member", user_id=teacher_user.id
    )
    student = Student(
        student_number="PUPIL-1", display_name="Pupil One", user_id=student_user.id
    )
    db.session.add_all([teacher, student])
    db.session.flush()
    school_class = SchoolClass(
        code="MATH-1", title="Mathematics", term="2026-A", teacher_id=teacher.id
    )
    db.session.add(school_class)
    db.session.flush()
    db.session.add(ClassEnrollment(class_id=school_class.id, student_id=student.id))
    face = FaceData(user_id=student_user.id, sample_index=0, is_active=True)
    face.set_embedding(make_embedding(11))
    db.session.add(face)
    db.session.commit()
    response = client.post(
        "/login", data={"username": teacher_user.username, "password": PASSWORD}
    )
    assert response.status_code == 302
    detector.set_default([FakeFace(make_embedding(11), centered_bbox(), pose_yaw=0)])
    return SimpleNamespace(
        teacher=teacher,
        teacher_user=teacher_user,
        student=student,
        student_user=student_user,
        face=face,
    )


def _start(client, student_id, **overrides):
    data = {
        "student_number": "PUPIL-1",
        "staff_password": PASSWORD,
        "identity_checked": True,
        "permission_recorded": True,
    }
    data.update(overrides)
    return client.post(
        f"/api/school/students/{student_id}/verify-face/challenge", json=data
    )


def test_school_enrollment_is_off_until_explicitly_enabled(app, client):
    assert not app.config["SCHOOL_ENROLLMENT_ENABLED"]
    assert client.get("/school/enrollment").status_code == 302  # login required
    assert (
        client.post("/api/school/students/1/verify-face/challenge").status_code == 401
    )


def test_only_assigned_teacher_can_view_or_start_verification(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    page = client.get("/school/enrollment")
    assert page.status_code == 200
    assert "PUPIL-1" in page.get_data(as_text=True)
    assert "Not verified" in page.get_data(as_text=True)

    stranger = make_user("other-student", PASSWORD)
    other_student = Student(
        student_number="PUPIL-2", display_name="Other Pupil", user_id=stranger.id
    )
    db.session.add(other_student)
    db.session.commit()
    assert (
        client.get(f"/school/students/{other_student.id}/verify-face").status_code
        == 404
    )
    assert _start(client, other_student.id).status_code == 404

    assert client.post("/logout").status_code == 302
    assert (
        client.post(
            "/login",
            data={"username": setup.student_user.username, "password": PASSWORD},
        ).status_code
        == 302
    )
    assert client.get("/school/enrollment").status_code == 403
    assert _start(client, setup.student.id).status_code == 403


def test_staff_checks_are_required_before_camera_challenge(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    for bad_data, status in (
        ({"student_number": "PUPIL-2"}, 400),
        ({"identity_checked": False}, 400),
        ({"permission_recorded": False}, 400),
        ({"staff_password": "wrong"}, 403),
    ):
        assert _start(client, setup.student.id, **bad_data).status_code == status
    assert SchoolFaceVerification.query.count() == 0


def test_live_staff_verification_binds_only_the_current_profile(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    assert not school_face_service.is_school_face_verified(setup.student)
    response = _start(client, setup.student.id)
    assert response.status_code == 200
    state = response.get_json()["state"]
    frame_url = f"/api/school/students/{setup.student.id}/verify-face/frame"
    while not state["complete"]:
        yaw = {"left": 30.0, "right": -30.0, "center": 0.0}[state["action"]]
        detector.push(
            [
                FakeFace(
                    make_embedding(11),
                    centered_bbox(),
                    pose_yaw=yaw,
                    yaw_ratio=yaw / 150,
                )
            ]
        )
        response = client.post(frame_url, json={"image": make_frame()})
        assert response.status_code == 200, response.get_json()
        payload = response.get_json()
        if "redirect" in payload:
            break
        state = payload["state"]
    assert payload["redirect"] == "/school/enrollment"
    assert school_face_service.is_school_face_verified(setup.student)
    verification = SchoolFaceVerification.query.one()
    assert verification.teacher_id == setup.teacher.id
    assert verification.user_id == setup.student_user.id
    assert len(verification.profile_digest) == 64

    # A student may change their own FaceLogin profile, but the school approval
    # never carries over to those replacement samples.
    setup.face.is_active = False
    replacement = FaceData(
        user_id=setup.student_user.id, sample_index=0, is_active=True
    )
    replacement.set_embedding(make_embedding(12))
    db.session.add(replacement)
    db.session.commit()
    assert not school_face_service.is_school_face_verified(setup.student)


def test_another_person_cannot_complete_staff_verification(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    state = _start(client, setup.student.id).get_json()["state"]
    frame_url = f"/api/school/students/{setup.student.id}/verify-face/frame"
    while not state["complete"]:
        yaw = {"left": 30.0, "right": -30.0, "center": 0.0}[state["action"]]
        detector.push(
            [
                FakeFace(
                    make_embedding(99),
                    centered_bbox(),
                    pose_yaw=yaw,
                    yaw_ratio=yaw / 150,
                )
            ]
        )
        response = client.post(frame_url, json={"image": make_frame()})
        payload = response.get_json()
        if response.status_code != 200:
            break
        state = payload["state"]
    assert response.status_code == 401
    assert SchoolFaceVerification.query.count() == 0
