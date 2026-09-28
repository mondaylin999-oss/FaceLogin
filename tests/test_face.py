"""
Face enrolment, identification, liveness and the biometric-privacy rules.

InsightFace itself is replaced by a scriptable fake detector (see conftest);
everything else -- JPEG decoding, quality gates, normalisation, the search
index, the transactions and the HTTP layer -- is the real implementation.
"""

from __future__ import annotations

import numpy as np
import pytest

from models.face_data import FaceData
from models.login_log import LoginLog, LoginMethod
from models.security_event import SecurityEvent
from services import identity_service
from services.face_service import FaceError, get_face_service
from tests.conftest import FakeFace, centered_bbox, make_embedding, make_frame, nudge

PASSWORD = "Str0ngPass!1"


# --- 1. Maths and decoding ---------------------------------------------
def test_cosine_distance_maths(app):
    service = get_face_service(app.config)
    a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    b = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    assert service.cosine_distance(a, a) == pytest.approx(0.0, abs=1e-6)
    assert service.cosine_distance(a, b) == pytest.approx(1.0, abs=1e-6)
    assert service.cosine_distance(a, -a) == pytest.approx(2.0, abs=1e-6)
    # Scale must not matter.
    assert service.cosine_distance(a, a * 7) == pytest.approx(0.0, abs=1e-6)


def test_embeddings_are_normalised(app):
    service = get_face_service(app.config)
    vector = service._normalise(np.array([3.0, 4.0], dtype=np.float32))
    assert float(np.linalg.norm(vector)) == pytest.approx(1.0, abs=1e-6)


def test_decode_frame_rejects_rubbish(app):
    service = get_face_service(app.config)
    for payload in ["", "not base64 at all!!!", "data:image/jpeg;base64,AAAA"]:
        with pytest.raises(FaceError) as excinfo:
            service.decode_frame(payload)
        assert excinfo.value.code == "bad_image"


def test_decode_frame_accepts_a_real_jpeg(app):
    image = get_face_service(app.config).decode_frame(make_frame())
    assert image.shape == (480, 640, 3)


# --- 2. Quality gates ---------------------------------------------------
def test_no_face_is_reported(app, detector):
    detector.set_default([])
    with pytest.raises(FaceError) as excinfo:
        get_face_service(app.config).analyse_payload(make_frame())
    assert excinfo.value.code == "no_face"
    assert "No face detected" in excinfo.value.message


def test_multiple_faces_are_rejected(app, detector):
    embedding = make_embedding(1)
    detector.set_default(
        [
            FakeFace(embedding, [10, 10, 210, 250]),
            FakeFace(make_embedding(2), [300, 10, 500, 250]),
        ]
    )
    with pytest.raises(FaceError) as excinfo:
        get_face_service(app.config).analyse_payload(make_frame())
    assert excinfo.value.code == "multiple_faces"
    assert "Only one person" in excinfo.value.message


def test_face_too_small_asks_the_user_to_move_closer(app, detector):
    detector.set_default([FakeFace(make_embedding(1), centered_bbox(ratio=0.08))])
    with pytest.raises(FaceError) as excinfo:
        get_face_service(app.config).analyse_payload(make_frame())
    assert excinfo.value.code == "too_far"
    assert "closer" in excinfo.value.message


def test_face_too_large_asks_the_user_to_move_back(app, detector):
    detector.set_default([FakeFace(make_embedding(1), centered_bbox(ratio=0.99))])
    with pytest.raises(FaceError) as excinfo:
        get_face_service(app.config).analyse_payload(make_frame())
    assert excinfo.value.code == "too_close"
    assert "farther" in excinfo.value.message


def test_weak_detection_is_rejected(app, detector):
    detector.set_default([FakeFace(make_embedding(1), centered_bbox(), det_score=0.62)])
    app.config["FACE_DET_SCORE_MIN"] = 0.80
    with pytest.raises(FaceError) as excinfo:
        get_face_service(app.config).analyse_payload(make_frame())
    assert excinfo.value.code == "low_confidence"


# --- 3. Enrolment through the HTTP API ---------------------------------
def test_enrolment_stores_samples_and_activates_them(
    client, logged_in, detector, enrol, db
):
    user = logged_in("alice", PASSWORD)
    enrol(make_embedding(10))

    active = FaceData.query.filter_by(user_id=user.id, is_active=True).all()
    assert len(active) == 3
    assert all(row.embedding_dim == 512 for row in active)
    assert FaceData.query.filter_by(is_active=False).count() == 0


def test_samples_are_staged_until_completion(client, logged_in, detector):
    user = logged_in("alice", PASSWORD)
    client.post("/api/face/register/start", json={"biometric_consent": True})
    detector.push([FakeFace(make_embedding(10), centered_bbox())])
    client.post("/api/face/register", json={"image": make_frame()})

    assert FaceData.query.filter_by(user_id=user.id, is_active=False).count() == 1
    assert FaceData.query.filter_by(user_id=user.id, is_active=True).count() == 0
    assert user.has_face is False


def test_cannot_finish_with_too_few_samples(client, logged_in, detector):
    logged_in("alice", PASSWORD)
    client.post("/api/face/register/start", json={"biometric_consent": True})
    detector.push([FakeFace(make_embedding(10), centered_bbox())])
    client.post("/api/face/register", json={"image": make_frame()})

    response = client.post("/api/face/register/complete")
    assert response.status_code == 400
    assert response.get_json()["code"] == "not_enough_samples"


def test_a_different_person_mid_enrolment_is_rejected(client, logged_in, detector):
    logged_in("alice", PASSWORD)
    client.post("/api/face/register/start", json={"biometric_consent": True})

    detector.push([FakeFace(make_embedding(10), centered_bbox())])
    assert (
        client.post("/api/face/register", json={"image": make_frame()}).status_code
        == 200
    )

    detector.push([FakeFace(make_embedding(999), centered_bbox())])  # somebody else
    response = client.post("/api/face/register", json={"image": make_frame()})
    assert response.status_code == 400
    assert response.get_json()["code"] == "inconsistent_face"


def test_a_face_already_owned_by_another_account_is_rejected(
    client, detector, enrol, make_user
):
    alice_face = make_embedding(10)
    make_user("alice", PASSWORD)
    make_user("bob", PASSWORD)

    client.post("/login", data={"username": "alice", "password": PASSWORD})
    enrol(alice_face)
    client.post("/logout")

    client.post("/login", data={"username": "bob", "password": PASSWORD})
    client.post("/api/face/register/start", json={"biometric_consent": True})
    detector.push([FakeFace(alice_face, centered_bbox())])
    response = client.post("/api/face/register", json={"image": make_frame()})
    assert response.status_code == 400
    assert response.get_json()["code"] == "already_registered"


def test_reregistration_keeps_the_old_profile_until_the_new_one_is_saved(
    client, logged_in, detector, enrol, db
):
    user = logged_in("alice", PASSWORD)
    enrol(make_embedding(10))
    first_ids = {
        row.id for row in FaceData.query.filter_by(user_id=user.id, is_active=True)
    }

    assert (
        client.post(
            "/api/face/reregister", json={"biometric_consent": True}
        ).status_code
        == 200
    )
    detector.push([FakeFace(make_embedding(20), centered_bbox())])
    client.post("/api/face/register", json={"image": make_frame()})

    # Old profile still active while the new one is only staged.
    still_active = {
        row.id for row in FaceData.query.filter_by(user_id=user.id, is_active=True)
    }
    assert still_active == first_ids

    detector.push([FakeFace(nudge(make_embedding(20), 0.05), centered_bbox())])
    client.post("/api/face/register", json={"image": make_frame()})
    assert client.post("/api/face/register/complete").status_code == 200

    new_active = {
        row.id for row in FaceData.query.filter_by(user_id=user.id, is_active=True)
    }
    assert new_active.isdisjoint(first_ids)
    assert FaceData.query.filter(FaceData.id.in_(first_ids)).count() == 0


def test_enrolment_requires_authentication(client):
    assert client.post("/api/face/register/start").status_code == 401
    assert client.post("/api/face/register", json={"image": "x"}).status_code == 401
    assert client.post("/api/face/reregister").status_code == 401


# --- 4. Identification --------------------------------------------------
def test_identify_finds_the_right_user_among_several(
    client, detector, enrol, make_user, app
):
    faces = {}
    for index, name in enumerate(("alice", "bob", "carol")):
        make_user(name, PASSWORD)
        client.post("/login", data={"username": name, "password": PASSWORD})
        faces[name] = make_embedding(100 + index)
        enrol(faces[name])
        client.post("/logout")

    for name, embedding in faces.items():
        result = identity_service.identify([nudge(embedding, 0.10, seed=5)])
        assert result.matched is True
        from models.user import User

        assert User.query.get(result.user_id).username == name


def test_an_unknown_face_is_refused(client, logged_in, detector, enrol):
    logged_in("alice", PASSWORD)
    enrol(make_embedding(10))
    result = identity_service.identify([make_embedding(4242)])
    assert result.matched is False
    assert result.reason == "no_match"


def test_identify_with_no_enrolled_faces(app):
    result = identity_service.identify([make_embedding(1)])
    assert result.matched is False
    assert result.reason == "no_enrolled_faces"


def test_an_ambiguous_match_is_refused(client, detector, enrol, make_user, app):
    """Two accounts holding near-identical faces must both fail closed."""
    twin = make_embedding(77)
    make_user("alice", PASSWORD)
    make_user("bob", PASSWORD)

    client.post("/login", data={"username": "alice", "password": PASSWORD})
    enrol(twin)
    client.post("/logout")

    # Bob enrols a near-twin: the duplicate guard is off for this scenario.
    app.config["FACE_REJECT_DUPLICATE_IDENTITY"] = False
    client.post("/login", data={"username": "bob", "password": PASSWORD})
    enrol(nudge(twin, 0.02, seed=3))
    client.post("/logout")

    app.config["FACE_MATCH_MARGIN"] = 0.20
    result = identity_service.identify([nudge(twin, 0.01, seed=11)])
    assert result.matched is False
    assert result.reason == "ambiguous"


def test_threshold_is_honoured(client, logged_in, detector, enrol, app):
    logged_in("alice", PASSWORD)
    embedding = make_embedding(10)
    enrol(embedding)
    probe = nudge(embedding, 0.6, seed=31)

    app.config["FACE_DISTANCE_THRESHOLD"] = 0.01
    assert identity_service.identify([probe]).matched is False

    app.config["FACE_DISTANCE_THRESHOLD"] = 1.90
    assert identity_service.identify([probe]).matched is True


def test_a_disabled_account_cannot_be_matched(client, logged_in, detector, enrol, db):
    user = logged_in("alice", PASSWORD)
    embedding = make_embedding(10)
    enrol(embedding)

    user.is_active = False
    db.session.commit()
    assert identity_service.identify([embedding]).matched is False


# --- 5. Face sign-in over HTTP -----------------------------------------
def test_face_login_signs_the_user_in_and_logs_it(
    client, make_user, detector, enrol, db
):
    make_user("alice", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    embedding = make_embedding(10)
    enrol(embedding)
    client.post("/logout")

    assert client.post("/api/face/login/challenge").status_code == 200
    detector.push([FakeFace(nudge(embedding, 0.08, seed=6), centered_bbox())])
    response = client.post("/api/face/login", json={"image": make_frame()})

    body = response.get_json()
    assert response.status_code == 200
    assert body["success"] is True
    assert body["redirect"].endswith("/dashboard")
    assert client.get("/dashboard").status_code == 200

    entry = LoginLog.query.filter_by(login_method=LoginMethod.FACE, success=True).one()
    assert entry.user_id is not None


def test_unknown_face_is_refused_and_offers_the_password(
    client, make_user, detector, enrol
):
    make_user("alice", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    enrol(make_embedding(10))
    client.post("/logout")

    client.post("/api/face/login/challenge")
    detector.push([FakeFace(make_embedding(9999), centered_bbox())])
    response = client.post("/api/face/login", json={"image": make_frame()})

    body = response.get_json()
    assert response.status_code == 401
    assert body["success"] is False
    assert body["message"] == "Face not recognized."
    assert body["code"] == "no_match"
    assert "/password-login" in body["fallback_url"]
    event = SecurityEvent.query.filter_by(event_type="failed_face_login").one()
    assert event.details == "no_match"
    assert client.get("/dashboard").status_code == 302  # still anonymous


def test_inactive_face_account_is_audited(client, make_user, detector, enrol, db):
    user = make_user("alice", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    enrol(make_embedding(10))
    client.post("/logout")

    user.is_active = False
    db.session.commit()

    client.post("/api/face/login/challenge")
    detector.push([FakeFace(make_embedding(10), centered_bbox())])
    response = client.post("/api/face/login", json={"image": make_frame()})

    assert response.status_code == 401
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="failed_face_login"
    ).one()
    assert event.details == "inactive_account"


def test_a_failed_face_login_never_creates_an_account(client, detector):
    from models.user import User

    before = User.query.count()
    client.post("/api/face/login/challenge")
    detector.push([FakeFace(make_embedding(1), centered_bbox())])
    client.post("/api/face/login", json={"image": make_frame()})
    assert User.query.count() == before


def test_face_login_never_accepts_a_username_from_the_request(
    client, make_user, detector, enrol
):
    """Requirement 17: the face decides who you are, not the request body."""
    make_user("alice", PASSWORD)
    make_user("bob", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    alice_face = make_embedding(10)
    enrol(alice_face)
    client.post("/logout")

    client.post("/api/face/login/challenge")
    detector.push([FakeFace(alice_face, centered_bbox())])
    response = client.post(
        "/api/face/login", json={"image": make_frame(), "username": "bob", "user_id": 2}
    )
    body = response.get_json()
    assert body["success"] is True
    assert body["username"] == "alice"  # the injected username was ignored


# --- 6. Liveness --------------------------------------------------------
def test_liveness_requires_every_challenge(
    liveness_app, client, make_user, detector, enrol
):
    make_user("alice", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    embedding = make_embedding(10)
    enrol(embedding)
    client.post("/logout")

    start = client.post("/api/face/login/challenge").get_json()
    assert start["liveness"] is True
    total = start["state"]["total"]
    assert total == 2

    frames_needed = []
    state = start["state"]
    for _ in range(total):
        action = state["action"]
        ratio = {"left": 0.9, "right": -0.9, "center": 0.0}[action]
        detector.push(
            [
                FakeFace(
                    nudge(embedding, 0.08, seed=6),
                    centered_bbox(),
                    yaw_ratio=ratio,
                    pose_yaw=40.0 if action != "center" else 2.0,
                )
            ]
        )
        body = client.post("/api/face/login", json={"image": make_frame()}).get_json()
        frames_needed.append(body)
        if body.get("redirect"):
            break
        state = body["state"]

    assert frames_needed[-1]["success"] is True
    assert frames_needed[-1]["redirect"].endswith("/dashboard")


def test_a_still_face_never_passes_the_turn_challenge(
    liveness_app, client, make_user, detector, enrol
):
    """A printed photo held still cannot satisfy a head-turn prompt."""
    make_user("alice", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    embedding = make_embedding(10)
    enrol(embedding)
    client.post("/logout")

    start = client.post("/api/face/login/challenge").get_json()
    if start["state"]["action"] == "center":
        pytest.skip("this sequence starts on 'center'")

    for _ in range(4):
        detector.push(
            [FakeFace(embedding, centered_bbox(), yaw_ratio=0.0, pose_yaw=0.0)]
        )
        body = client.post("/api/face/login", json={"image": make_frame()}).get_json()
        assert body.get("passed") is not True
        assert not body.get("redirect")

    assert client.get("/dashboard").status_code == 302


def test_a_stale_challenge_is_refused_and_audited(liveness_app, client, detector):
    from services.liveness import challenge_store

    client.post("/api/face/login/challenge")
    challenge_store.clear()
    detector.push([FakeFace(make_embedding(1), centered_bbox())])
    response = client.post("/api/face/login", json={"image": make_frame()})
    assert response.status_code == 409
    assert response.get_json()["code"] == "challenge_expired"

    event = SecurityEvent.query.filter_by(
        event_type="failed_face_login", details="challenge_expired"
    ).one()
    assert event.user_id is None


def test_liveness_exhaustion_is_audited(
    liveness_app, client, make_user, detector, enrol, app
):
    app.config["LIVENESS_MAX_ATTEMPTS"] = 1
    make_user("alice", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    embedding = make_embedding(10)
    enrol(embedding)
    client.post("/logout")

    start = client.post("/api/face/login/challenge").get_json()
    assert start["liveness"] is True

    for _ in range(3):
        detector.push(
            [FakeFace(embedding, centered_bbox(), yaw_ratio=0.0, pose_yaw=0.0)]
        )
        response = client.post("/api/face/login", json={"image": make_frame()})
        if response.get_json().get("code") == "liveness_failed":
            break

    body = response.get_json()
    assert body["code"] == "liveness_failed"
    event = SecurityEvent.query.filter_by(
        event_type="failed_face_login", details="liveness_exhausted"
    ).one()
    assert event.user_id is None


def test_liveness_sequence_always_ends_facing_the_camera():
    from services.liveness import build_sequence

    for count in (1, 2, 3, 4):
        sequence = build_sequence(count)
        assert sequence[-1] == "center"
        assert len(sequence) == max(1, count)


# --- 7. Deletion and privacy -------------------------------------------
def test_face_deletion_requires_the_password(client, logged_in, detector, enrol):
    logged_in("alice", PASSWORD)
    enrol(make_embedding(10))

    refused = client.post("/api/face/delete", json={"password": "Wr0ngPass!"})
    assert refused.status_code == 403
    assert FaceData.query.count() == 3

    accepted = client.post("/api/face/delete", json={"password": PASSWORD})
    assert accepted.status_code == 200
    assert FaceData.query.count() == 0
    event = SecurityEvent.query.filter_by(user_id=1, event_type="face_deleted").one()
    assert event.details == "face_deleted"


def test_face_deletion_wrong_password_is_audited(client, logged_in, detector, enrol):
    user = logged_in("alice", PASSWORD)
    enrol(make_embedding(10))

    response = client.post("/api/face/delete", json={"password": "Wr0ngPass!"})
    assert response.status_code == 403
    assert response.get_json()["code"] == "invalid_credentials"

    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.FACE
    ).one()
    assert entry.success is False
    assert entry.detail == "invalid_credentials"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_face_login",
        details="invalid_credentials",
    ).one()
    assert event.details == "invalid_credentials"


def test_face_enrollment_creates_a_security_event(client, logged_in, detector, enrol):
    logged_in("alice", PASSWORD)
    enrol(make_embedding(10))

    event = SecurityEvent.query.filter_by(user_id=1, event_type="face_enrolled").one()
    assert event.details == "explicit_consent_v1"


def test_password_sign_in_still_works_after_face_deletion(
    client, logged_in, detector, enrol
):
    logged_in("alice", PASSWORD)
    enrol(make_embedding(10))
    client.post("/api/face/delete", json={"password": PASSWORD})
    client.post("/logout")

    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 302


def test_no_endpoint_ever_returns_an_embedding(client, logged_in, detector, enrol):
    logged_in("alice", PASSWORD)
    enrol(make_embedding(10))

    for path in ("/api/face/status", "/dashboard", "/profile"):
        response = client.get(path)
        body = response.data.decode("utf-8", "ignore")
        assert "face_embedding" not in body
        assert "face_encoding" not in body
        # A 512-float JSON array would contain many comma-separated decimals.
        assert "0.0" not in body or "[0." not in body


def test_face_status_returns_metadata_only(client, logged_in, detector, enrol):
    logged_in("alice", PASSWORD)
    enrol(make_embedding(10))
    body = client.get("/api/face/status").get_json()
    assert body["registered"] is True
    assert body["count"] == 3
    for sample in body["samples"]:
        assert set(sample) == {
            "id",
            "created_at",
            "updated_at",
            "model",
            "dimensions",
            "quality",
            "is_active",
        }


def test_deleting_a_user_deletes_their_biometric_data(
    client, logged_in, detector, enrol, db
):
    user = logged_in("alice", PASSWORD)
    enrol(make_embedding(10))
    assert FaceData.query.count() == 3

    db.session.delete(user)
    db.session.commit()
    assert FaceData.query.count() == 0


# --- 8. The search index ------------------------------------------------
def test_index_picks_up_new_enrolments_without_a_restart(
    client, logged_in, detector, enrol
):
    from services.face_index import get_index

    logged_in("alice", PASSWORD)
    assert get_index().warm() == 0

    embedding = make_embedding(10)
    enrol(embedding)
    assert get_index().warm() == 3
    assert get_index().search(embedding, top_k=1)[0].distance < 0.2


def test_index_survives_a_corrupt_row(client, logged_in, detector, enrol, db):
    from services.face_index import get_index

    logged_in("alice", PASSWORD)
    embedding = make_embedding(10)
    enrol(embedding)

    broken = FaceData.query.first()
    broken.face_embedding = "}{ not json"
    db.session.commit()

    get_index().invalidate()
    assert get_index().warm() == 2  # the good rows still load
    assert identity_service.identify([embedding]).matched is True


# --- 9. Model-pack compatibility (buffalo_sc vs buffalo_l) -------------
def test_yaw_works_without_a_pose_estimate(app, detector):
    """buffalo_sc has no landmark model, so InsightFace sets no `pose`.

    Verified against the real pack: `getattr(face, "pose", None)` is None
    there. The head-turn liveness check must still work, using the five
    detector keypoints. This test locks that path in.
    """
    service = get_face_service(app.config)

    # pose_yaw=None -> the FakeFace has no `pose` attribute at all.
    for ratio, expect_positive in ((0.9, True), (-0.9, False)):
        detector.push([FakeFace(make_embedding(1), centered_bbox(), yaw_ratio=ratio)])
        sample = service.analyse_payload(make_frame())
        assert abs(sample.yaw) > 16.0, "a clear head turn must exceed the threshold"
        assert (
            sample.yaw > 0
        ) is expect_positive, "the sign must come from the keypoints"

    detector.push([FakeFace(make_embedding(1), centered_bbox(), yaw_ratio=0.0)])
    assert abs(service.analyse_payload(make_frame()).yaw) < 10.0


def test_pose_magnitude_is_used_when_available(app, detector):
    """buffalo_l provides 3D landmarks, so the pose estimate supplies degrees."""
    service = get_face_service(app.config)
    detector.push(
        [FakeFace(make_embedding(1), centered_bbox(), yaw_ratio=0.5, pose_yaw=42.0)]
    )
    sample = service.analyse_payload(make_frame())
    assert sample.yaw == pytest.approx(42.0, abs=0.1)


def test_a_malformed_pose_falls_back_to_keypoints(app, detector):
    """A pose array of the wrong shape must not break sign-in."""
    service = get_face_service(app.config)
    face = FakeFace(make_embedding(1), centered_bbox(), yaw_ratio=0.9)
    face.pose = np.array([1.0], dtype=np.float32)  # too short to be [p, y, r]
    detector.push([face])
    sample = service.analyse_payload(make_frame())
    assert sample.yaw > 16.0


def test_liveness_evaluates_a_keypoint_only_yaw(app):
    """The challenge check works on a yaw derived from keypoints alone."""
    from services import liveness

    app.config.update(LIVENESS_YAW_THRESHOLD=16.0, LIVENESS_CENTER_YAW_MAX=10.0)
    assert liveness.evaluate("left", 40.0, app.config)[0] is True
    assert liveness.evaluate("left", 5.0, app.config)[0] is False
    assert liveness.evaluate("right", -40.0, app.config)[0] is True
    assert liveness.evaluate("center", 2.0, app.config)[0] is True
    assert liveness.evaluate("center", 30.0, app.config)[0] is False


def test_the_shipped_model_root_is_resolved(app, tmp_path):
    """A project-local insightface_model/models/ folder is picked up as root."""
    service = get_face_service(app.config)

    app.config["INSIGHTFACE_ROOT"] = str(tmp_path / "explicit")
    assert service._resolve_model_root() == str(tmp_path / "explicit")

    app.config["INSIGHTFACE_ROOT"] = ""
    app.config["BASE_DIR"] = tmp_path
    assert service._resolve_model_root() == ""  # no models/ dir yet

    (tmp_path / "insightface_model" / "models").mkdir(parents=True)
    assert service._resolve_model_root() == str(tmp_path / "insightface_model")
