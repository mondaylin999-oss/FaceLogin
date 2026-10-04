"""School biometrics fail closed while manual attendance remains available."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from models.face_data import FaceData
from models.school import AttendanceCorrection, AttendanceRecord, SchoolFaceVerification
from services import school_face_service, school_policy_service
from services import identity_service
from tests.conftest import make_embedding
from tests.test_school_attendance import PASSWORD, _as_student, _open, _setup

ROOT = Path(__file__).resolve().parents[1]


def test_safeguards_schema_and_migration(db):
    for path in (
        ROOT / "database" / "schema.sql",
        ROOT / "database" / "migrate_existing.sql",
        ROOT
        / "supabase"
        / "migrations"
        / "20261004160000_add_student_biometric_safeguards.sql",
    ):
        sql = path.read_text(encoding="utf-8")
        assert "biometric_opted_out" in sql
        assert "biometric_opted_out_at" in sql


def test_biometric_gate_requires_all_operator_attestations(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    assert school_policy_service.policy_ready()
    for key, value in (
        ("SCHOOL_BIOMETRIC_APPROVED", False),
        ("SCHOOL_PILOT_APPROVED", False),
        ("SCHOOL_PILOT_REPORT_REFERENCE", ""),
        ("SCHOOL_PILOT_REVIEW_BY", ""),
        ("SCHOOL_PILOT_REVIEW_BY", "2000-01-01"),
        ("SCHOOL_BIOMETRIC_APPROVAL_REFERENCE", ""),
        ("SCHOOL_PRIVACY_ASSESSMENT_REFERENCE", ""),
        ("SCHOOL_BIOMETRIC_JURISDICTION", ""),
        ("SCHOOL_BIOMETRIC_RETENTION_DAYS", 0),
        ("SCHOOL_MANUAL_ATTENDANCE_ENABLED", False),
    ):
        original = app.config[key]
        app.config[key] = value
        assert not school_policy_service.policy_ready()
        assert not school_face_service.is_school_face_verified(setup.student)
        app.config[key] = original
    app.config["SCHOOL_BIOMETRIC_APPROVED"] = False
    assert (
        client.post(
            f"/api/school/students/{setup.student.id}/verify-face/challenge",
            json={"student_number": setup.student.student_number},
        ).status_code
        == 403
    )


def test_expired_pilot_blocks_biometrics_but_not_manual_checkin(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    app.config["SCHOOL_PILOT_REVIEW_BY"] = "2000-01-01"
    assert not school_policy_service.policy_ready()
    assert not school_face_service.is_school_face_verified(setup.student)
    assert (
        client.post(
            f"/api/school/students/{setup.student.id}/verify-face/challenge",
            json={"student_number": setup.student.student_number},
        ).status_code
        == 403
    )
    assert _open(client, setup).status_code == 302
    assert (
        client.post(
            f"/school/attendance/{setup.lesson.id}/manual/{setup.student.id}",
            data={
                "student_number": "AS-1",
                "reason": "Student checked at classroom door",
                "identity_checked": "yes",
            },
        ).status_code
        == 302
    )


def test_manual_checkin_works_without_biometrics_and_is_audited(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    app.config["SCHOOL_BIOMETRIC_APPROVED"] = False
    assert identity_service.delete_face_data(setup.student_user) == 1
    assert _open(client, setup).status_code == 302
    url = f"/school/attendance/{setup.lesson.id}/manual/{setup.student.id}"
    assert client.get(f"/school/attendance/{setup.lesson.id}/review").status_code == 200
    assert (
        client.post(
            url,
            data={
                "student_number": "WRONG",
                "reason": "Seen in class",
                "identity_checked": "yes",
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            url, data={"student_number": "AS-1", "reason": "Seen in class"}
        ).status_code
        == 400
    )
    response = client.post(
        url,
        data={
            "student_number": "AS-1",
            "reason": "Student checked at the classroom door",
            "identity_checked": "yes",
        },
    )
    assert response.status_code == 302
    record = AttendanceRecord.query.one()
    assert record.status == "needs_review"
    assert record.recorded_by_user_id == setup.teacher_user.id
    assert AttendanceCorrection.query.one().reason.startswith("Manual check-in:")
    assert (
        client.post(
            url,
            data={
                "student_number": "AS-1",
                "reason": "Another check-in attempt",
                "identity_checked": "yes",
            },
        ).status_code
        == 409
    )
    assert AttendanceRecord.query.count() == 1
    _as_student(client, setup)
    assert (
        client.post(
            url,
            data={
                "student_number": "AS-1",
                "reason": "Not a staff observation",
                "identity_checked": "yes",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/school/check-in/{setup.lesson.id}/challenge",
            json={"student_number": "AS-1"},
        ).status_code
        == 403
    )


def test_student_opt_out_deletes_face_but_keeps_manual_attendance(
    app, db, client, make_user, detector
):
    setup = _setup(app, db, client, make_user, detector)
    _as_student(client, setup)
    page = client.get("/school/biometrics")
    assert page.status_code == 200
    assert "non-biometric" in page.get_data(as_text=True)
    url = "/school/biometrics/opt-out"
    assert (
        client.post(
            url, data={"password": "wrong", "confirm": "DELETE FACE"}
        ).status_code
        == 400
    )
    assert FaceData.query.filter_by(user_id=setup.student_user.id).count() == 1
    assert (
        client.post(
            url, data={"password": PASSWORD, "confirm": "DELETE FACE"}
        ).status_code
        == 302
    )
    db.session.refresh(setup.student)
    assert setup.student.biometric_opted_out
    assert FaceData.query.filter_by(user_id=setup.student_user.id).count() == 0
    assert not school_face_service.is_school_face_verified(setup.student)
    assert app.config["SCHOOL_MANUAL_ATTENDANCE_ENABLED"]
    replacement = FaceData(
        user_id=setup.student_user.id, sample_index=0, is_active=True
    )
    replacement.set_embedding(make_embedding(12))
    db.session.add(replacement)
    db.session.commit()
    assert not school_face_service.is_school_face_verified(setup.student)


def test_failed_opt_out_cleanup_still_blocks_school_biometrics(
    app, db, client, make_user, detector, monkeypatch
):
    setup = _setup(app, db, client, make_user, detector)
    _as_student(client, setup)

    def fail_cleanup(_user):
        raise OSError("synthetic storage failure")

    monkeypatch.setattr(identity_service, "delete_face_data", fail_cleanup)
    response = client.post(
        "/school/biometrics/opt-out",
        data={"password": PASSWORD, "confirm": "DELETE FACE"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "deletion did not finish" in response.get_data(as_text=True)
    db.session.refresh(setup.student)
    assert setup.student.biometric_opted_out
    assert FaceData.query.filter_by(user_id=setup.student_user.id).count() == 1
    assert not school_face_service.is_school_face_verified(setup.student)
    monkeypatch.undo()
    cleanup = app.test_cli_runner().invoke(args=["purge-school-face-data", "--apply"])
    assert cleanup.exit_code == 0, cleanup.output
    assert FaceData.query.filter_by(user_id=setup.student_user.id).count() == 0


def test_retention_cleanup_is_dry_run_until_apply(app, db, client, make_user, detector):
    setup = _setup(app, db, client, make_user, detector)
    old = datetime.now(timezone.utc) - timedelta(days=400)
    verification = SchoolFaceVerification.query.one()
    verification.verified_at = old
    setup.face.created_at = old
    db.session.commit()
    assert not school_face_service.is_school_face_verified(setup.student)
    runner = app.test_cli_runner()
    dry = runner.invoke(args=["purge-school-face-data"])
    assert dry.exit_code == 0, dry.output
    assert "Dry run: 1" in dry.output
    assert FaceData.query.filter_by(user_id=setup.student_user.id).count() == 1
    applied = runner.invoke(args=["purge-school-face-data", "--apply"])
    assert applied.exit_code == 0, applied.output
    assert "Deleted 1 face sample" in applied.output
    assert FaceData.query.filter_by(user_id=setup.student_user.id).count() == 0
