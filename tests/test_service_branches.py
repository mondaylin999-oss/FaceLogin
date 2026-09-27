"""Direct service contracts: failure paths use real transactions and synthetic data."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from models.face_data import FaceData
from models.login_log import LoginLog, LoginMethod
from models.security_event import SecurityEvent
from models.user import User
from services import auth_service as auth
from services import (
    face_index,
    identity_service as identity,
    liveness,
    login_service as history,
)
from services.face_service import FaceError

PASSWORD = "Str0ngPass!1"


@pytest.fixture
def fail_commit_once(db, monkeypatch):
    """Fail the next commit, then allow audit/recovery commits normally."""
    original = db.session.commit

    def install(error):
        calls = []

        def commit():
            calls.append(True)
            if len(calls) == 1:
                raise error
            return original()

        monkeypatch.setattr(db.session, "commit", commit)
        return calls

    return install


@pytest.fixture
def face_row(db):
    def create(user, vector=(1.0, 0.0, 0.0), *, active=True, image_path=None):
        row = FaceData(user_id=user.id, is_active=active, image_path=image_path)
        row.set_embedding(vector)
        db.session.add(row)
        db.session.commit()
        return row

    return create


@pytest.mark.parametrize(
    "error,code",
    [
        (IntegrityError("synthetic", {}, Exception("synthetic")), "duplicate_username"),
        (SQLAlchemyError("synthetic"), "server_error"),
    ],
)
def test_registration_commit_failure_rolls_back_and_audits(
    app, db, fail_commit_once, error, code
):
    fail_commit_once(error)
    result = auth.register_user("newuser", PASSWORD, PASSWORD)
    assert not result.ok and result.user is None and result.code == code
    assert User.query.count() == 0
    assert (
        SecurityEvent.query.filter_by(
            event_type="failed_registration", details=code
        ).count()
        == 1
    )


def test_blank_lookup_and_disabled_lockout(app, make_user):
    assert auth.find_by_username(None) is None
    assert auth.find_by_username("   ") is None
    app.config["LOGIN_LOCKOUT_THRESHOLD"] = 0
    user = make_user()
    assert auth.authenticate_password(user.username, None).code == "invalid_credentials"
    assert user.failed_login_attempts == 0 and user.locked_until is None


def test_success_clears_expired_lock_and_failure_count(app, db, make_user):
    user = make_user()
    user.failed_login_attempts = 4
    user.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.session.commit()
    assert auth.authenticate_password(user.username, PASSWORD).ok
    db.session.expire_all()
    assert user.failed_login_attempts == 0 and user.locked_until is None


def test_new_lockout_can_hide_message_and_backoff_is_capped(
    app, make_user, monkeypatch
):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(auth, "_now_utc", lambda: now)
    app.config.update(
        LOGIN_LOCKOUT_THRESHOLD=1,
        LOGIN_LOCKOUT_SECONDS=10,
        LOGIN_LOCKOUT_MAX_SECONDS=15,
        LOGIN_LOCKOUT_REVEAL=False,
    )
    user = make_user()
    result = auth.authenticate_password(user.username, "wrong")
    assert (
        result.code == "account_locked" and result.message == auth.GENERIC_LOGIN_FAILURE
    )
    assert auth._as_utc(user.locked_until) == now + timedelta(seconds=10)
    auth._record_failed_login(user)
    assert auth._as_utc(user.locked_until) == now + timedelta(seconds=15)
    assert auth._as_utc(None) is None
    assert auth._as_utc(now) is now
    assert auth._as_utc(now.replace(tzinfo=None)) == now


@pytest.mark.parametrize(
    "new,confirmation",
    [
        ("BrandNew!2026", "Different!2026"),
        (PASSWORD, PASSWORD),
    ],
)
def test_password_change_rejects_confirmation_and_reuse(
    app, make_user, new, confirmation
):
    user = make_user()
    with app.test_request_context("/profile/password"):
        result = auth.change_password(user, PASSWORD, new, confirmation)
    assert not result.ok and result.code == "invalid_input"
    assert user.check_password(PASSWORD)
    assert (
        LoginLog.query.filter_by(
            user_id=user.id, success=False, detail="invalid_input"
        ).count()
        == 1
    )


def test_password_change_commit_failure_preserves_old_hash(
    app, make_user, fail_commit_once
):
    user = make_user()
    old_hash = user.password_hash
    fail_commit_once(SQLAlchemyError("synthetic"))
    result = auth.change_password(user, PASSWORD, "BrandNew!2026", "BrandNew!2026")
    assert not result.ok and result.code == "server_error"
    assert user.password_hash == old_hash
    assert SecurityEvent.query.filter_by(event_type="password_changed").count() == 0


@pytest.mark.parametrize(
    "target,expected",
    [
        (None, "/fallback"),
        ("/profile", "/profile"),
        ("relative", "/fallback"),
        ("//evil.example", "/fallback"),
        ("https://evil.example", "/fallback"),
        ("javascript:alert(1)", "/fallback"),
    ],
)
def test_redirect_without_request(target, expected):
    assert auth.resolve_after_login_target(target, fallback_url="/fallback") == expected


def test_redirect_with_request(app):
    with app.test_request_context("/login"):
        assert auth.resolve_after_login_target("/profile") == "/profile"
        assert auth.resolve_after_login_target("https://evil.example") == "/dashboard"


def test_history_invalid_method_and_failed_commit(app, make_user, fail_commit_once):
    user = make_user()
    with app.test_request_context("/login"):
        with pytest.raises(ValueError, match="Unknown login method"):
            history.record_login(user, "invalid")
        fail_commit_once(SQLAlchemyError("synthetic"))
        assert history.record_login(user, LoginMethod.PASSWORD) is None
    assert LoginLog.query.count() == 0


def test_history_deferred_commit_and_anonymous_detail(app, db):
    with app.test_request_context("/login"):
        entry = history.record_login(
            None, LoginMethod.FACE, success=False, detail="x" * 150, commit=False
        )
    assert entry in db.session.new and entry.id is None
    assert entry.user_id is None and entry.detail == "x" * 120
    db.session.rollback()
    assert LoginLog.query.count() == 0


def test_history_filters_order_limits_and_statistics(db, make_user):
    user, other = make_user(), make_user("other")
    now = datetime.now(timezone.utc)
    rows = [
        LoginLog(
            user_id=user.id,
            login_method=LoginMethod.PASSWORD,
            success=True,
            login_time=now - timedelta(days=40),
        ),
        LoginLog(
            user_id=user.id, login_method=LoginMethod.FACE, success=True, login_time=now
        ),
        LoginLog(
            user_id=user.id,
            login_method=LoginMethod.PASSKEY,
            success=True,
            login_time=now,
        ),
        LoginLog(
            user_id=user.id,
            login_method=LoginMethod.PASSWORD,
            success=False,
            login_time=now,
        ),
        LoginLog(
            user_id=user.id,
            login_method=LoginMethod.FACE,
            success=False,
            login_time=now - timedelta(days=8),
        ),
        LoginLog(
            user_id=other.id,
            login_method=LoginMethod.FACE,
            success=True,
            login_time=now,
        ),
    ]
    assert history.last_login_before_current(user) is None
    db.session.add_all(rows)
    db.session.commit()
    assert history.recent_logins(user, 0) == [rows[2]]
    assert history.last_login_before_current(user) == rows[1]
    page = history.history_page(user, page=0, per_page=200)
    assert page.page == 1 and page.per_page == 100 and page.total == 5
    assert page.items[:2] == [rows[3], rows[2]]
    assert history.history_page(user, page=100).items == []
    assert history.history_page(user, per_page=-1).per_page == 1
    assert history.login_statistics(user) == {
        "total": 3,
        "face": 1,
        "password": 1,
        "passkey": 1,
        "last_30_days": 2,
        "failed_last_7_days": 1,
    }


@pytest.mark.parametrize(
    "key,yaw,passed",
    [
        ("center", 10, True),
        ("center", -10, True),
        ("center", 11, False),
        ("left", 16, True),
        ("left", 15, False),
        ("right", -16, True),
        ("right", -15, False),
    ],
)
def test_liveness_boundary_decisions(key, yaw, passed):
    result, message = liveness.evaluate(key, yaw, {})
    assert result is passed and message
    assert liveness.LivenessEvaluation(result, message).to_dict() == {
        "passed": passed,
        "message": message,
    }


def test_liveness_unknown_action_and_deterministic_sequence():
    with pytest.raises(ValueError, match="Unknown liveness challenge"):
        liveness.evaluate("unknown", 0, {})
    rng = SimpleNamespace(shuffle=lambda turns: turns.reverse())
    assert liveness.build_sequence(4, rng) == ["right", "left", "right", "center"]
    assert liveness.build_sequence(0, rng) == ["center"]


def test_challenge_capacity_expiry_discard_and_public_state(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(liveness.time, "time", lambda: clock[0])
    store = liveness.ChallengeStore(max_sessions=1)
    first = store.create(["left", "center"], 1)
    first.created_at = clock[0]
    assert first.expires_at == 105 and not first.expired
    first.embeddings.append(np.array([1.0, 0.0]))
    state = first.public_state()
    assert state["action"] == "left" and state["seconds_left"] == 5
    assert "embeddings" not in state
    second = store.create(["center"], 10)
    assert store.get(first.challenge_id) is None and store.size == 1
    second.step = 1
    assert second.complete and second.current_key == "center"
    assert second.public_state() == {
        "challenge_id": second.challenge_id,
        "step": 1,
        "total": 1,
        "complete": True,
    }
    second.embeddings.append(np.array([1.0, 0.0]))
    store.discard(second.challenge_id)
    assert second.embeddings == [] and store.size == 0
    store.discard(None)
    store.discard("unknown")
    assert store.get(None) is None
    expired = store.create(["center"], 5)
    expired.embeddings.append(np.array([1.0, 0.0]))
    clock[0] = 106
    assert expired.expired
    assert store.get(expired.challenge_id) is None and expired.embeddings == []
    store.create(["center"], 5)
    store.clear()
    assert store.size == 0


def test_expiry_between_purge_and_get(monkeypatch):
    store = liveness.ChallengeStore()
    session = store.create(["center"], 5)
    monkeypatch.setattr(store, "_purge_locked", lambda: None)
    monkeypatch.setattr(liveness.time, "time", lambda: session.expires_at + 1)
    assert store.get(session.challenge_id) is None and store.size == 0


def test_index_empty_zero_dimension_and_candidate_similarity(app, make_user, face_row):
    index = face_index.InMemoryEmbeddingIndex()
    assert index.warm() == 0 and index.search(np.array([1.0, 0.0, 0.0])) == []
    with pytest.raises(ValueError, match="zero-length"):
        index.search(np.zeros(3))
    face_row(make_user())
    assert index.search(np.array([1.0, 0.0])) == []
    assert face_index.Candidate(1, 2, 0.25).similarity == 0.75


def test_index_skips_corruption_zero_and_mixed_dimensions(db, make_user, face_row):
    user = make_user()
    corrupt = face_row(user)
    corrupt.face_embedding = "not-json"
    face_row(user, (0.0, 0.0, 0.0))
    face_row(user, (1.0, 0.0))
    good = face_row(user)
    face_row(user, active=False)
    db.session.commit()
    index = face_index.InMemoryEmbeddingIndex()
    assert index.warm() == 1
    assert [
        hit.face_id for hit in index.search(np.array([2.0, 0.0, 0.0]), top_k=0)
    ] == [good.id]
    assert index.warm() == 1
    index.invalidate()
    assert index.size == 0 and index.warm() == 1


def test_index_only_invalid_rows_and_singleton_second_lock_check(
    db, make_user, face_row, monkeypatch
):
    face_row(make_user(), (0.0, 0.0, 0.0))
    assert face_index.InMemoryEmbeddingIndex().warm() == 0
    replacement = face_index.InMemoryEmbeddingIndex()

    class RacingLock:
        def __enter__(self):
            monkeypatch.setattr(face_index, "_index", replacement)

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(face_index, "_index", None)
    monkeypatch.setattr(face_index, "_index_lock", RacingLock())
    assert face_index.get_index() is replacement


def test_identity_empty_cancel_delete_verify_and_missing_owner(
    app, make_user, monkeypatch
):
    user = make_user()
    assert identity.cancel_enrollment(user) == identity.delete_face_data(user) == 0
    assert identity.verify_against_user(user, np.array([1.0, 0.0, 0.0])) == (
        False,
        None,
    )
    assert identity.identify([]).reason == "no_match"
    index = SimpleNamespace(
        search=lambda *args, **kwargs: [face_index.Candidate(9999, 1, 0.1)]
    )
    monkeypatch.setattr(identity, "get_index", lambda: index)
    assert identity.identify(np.array([1.0, 0.0, 0.0])).reason == "no_match"


def test_identity_verify_skips_corrupt_and_uses_best_distance(db, make_user, face_row):
    user = make_user()
    bad = face_row(user)
    bad.face_embedding = "invalid"
    face_row(user, (0.0, 1.0, 0.0))
    face_row(user, (1.0, 0.0, 0.0))
    face_row(user, (0.0, 0.0, 1.0))
    db.session.commit()
    passed, distance = identity.verify_against_user(user, np.array([1.0, 0.0, 0.0]))
    assert passed and distance == pytest.approx(0.0)


def test_identity_staged_corruption_cap_and_storage_cleanup(
    app, db, make_user, face_row, monkeypatch, fail_commit_once
):
    user = make_user()
    row = face_row(user, active=False)
    row.face_embedding = "invalid"
    db.session.commit()
    sample = SimpleNamespace(embedding=np.array([1.0, 0.0, 0.0]), det_score=0.95)
    service = SimpleNamespace(
        decode_frame=lambda payload: np.zeros((4, 4, 3)),
        analyse=lambda image: sample,
        cosine_distance=lambda a, b: 0.0,
    )
    monkeypatch.setattr(identity, "get_face_service", lambda config: service)
    app.config.update(STORE_FACE_IMAGES=True, FACE_REJECT_DUPLICATE_IDENTITY=False)
    monkeypatch.setattr(identity, "_store_image", lambda image, sample: "synthetic.jpg")
    deleted = []
    monkeypatch.setattr(
        identity, "_delete_image", lambda row: deleted.append(row.image_path)
    )
    result, returned = identity.add_sample(user, b"synthetic")
    assert result.captured == 2 and returned is sample
    fail_commit_once(SQLAlchemyError("synthetic"))
    with pytest.raises(SQLAlchemyError):
        identity.add_sample(user, b"synthetic")
    assert deleted == ["synthetic.jpg"] and identity.progress(user).captured == 2
    identity.add_sample(user, b"synthetic")
    with pytest.raises(FaceError) as raised:
        identity.add_sample(user, b"synthetic")
    assert raised.value.code == "enough_samples"
    assert identity.cancel_enrollment(user) == 3
    assert identity.progress(user).captured == 0


@pytest.mark.parametrize("operation", ["finalise_enrollment", "delete_face_data"])
def test_identity_transaction_failure_preserves_rows_and_cache(
    app, db, make_user, face_row, monkeypatch, fail_commit_once, operation
):
    user = make_user()
    active = face_row(user)
    pending = [face_row(user, active=False), face_row(user, active=False)]
    invalidations = []
    monkeypatch.setattr(
        identity,
        "get_index",
        lambda: SimpleNamespace(invalidate=lambda: invalidations.append(True)),
    )
    fail_commit_once(SQLAlchemyError("synthetic"))
    with pytest.raises(SQLAlchemyError):
        getattr(identity, operation)(user)
    assert FaceData.query.count() == 3 and active.is_active
    assert all(not row.is_active for row in pending) and invalidations == []


def test_conflict_skips_self_and_far_candidate(app, monkeypatch):
    hits = [
        face_index.Candidate(1, 1, 0.0),
        face_index.Candidate(2, 2, 0.9),
        face_index.Candidate(3, 3, 0.2),
    ]
    monkeypatch.setattr(
        identity,
        "get_index",
        lambda: SimpleNamespace(search=lambda *args, **kwargs: hits),
    )
    assert identity._find_conflicting_owner(np.array([1.0]), exclude_user_id=1) == 3
    hits.pop()
    assert identity._find_conflicting_owner(np.array([1.0]), exclude_user_id=1) is None


def test_store_crop_and_delete_with_basename(app, tmp_path):
    app.config["UPLOAD_FOLDER"] = str(tmp_path / "private")
    sample = SimpleNamespace(bbox=(2, 2, 6, 6))
    name = identity._store_image(np.ones((8, 8, 3), dtype=np.uint8), sample)
    assert name and (tmp_path / "private" / name).is_file()
    identity._delete_image(SimpleNamespace(image_path="../" + name))
    assert not (tmp_path / "private" / name).exists()
    identity._delete_image(SimpleNamespace(image_path=name))
    assert (
        identity._store_image(np.ones((8, 8, 3)), SimpleNamespace(bbox=(0, 0, 0, 0)))
        is None
    )


def test_image_retention_disabled_recent_old_and_no_timestamp(
    app, db, make_user, face_row, tmp_path, monkeypatch
):
    app.config.update(UPLOAD_FOLDER=str(tmp_path), FACE_IMAGE_RETENTION_DAYS=0)
    assert identity.purge_expired_images() == 0
    user = make_user()
    old = face_row(user, image_path="old.jpg")
    recent = face_row(user, image_path="recent.jpg")
    old.created_at = datetime.now(timezone.utc) - timedelta(days=10)
    db.session.commit()
    app.config["FACE_IMAGE_RETENTION_DAYS"] = 5
    assert identity.purge_expired_images() == 1
    assert old.image_path is None and recent.image_path == "recent.jpg"
    assert identity.purge_expired_images() == 0
    # Invalid legacy timestamps cannot be stored by today's NOT NULL schema;
    # exercise defensive handling with a synthetic query result instead.
    from unittest.mock import Mock

    query = Mock()
    query.filter.return_value.all.return_value = [SimpleNamespace(created_at=None)]
    monkeypatch.setattr(
        identity,
        "FaceData",
        SimpleNamespace(query=query, image_path=FaceData.image_path),
    )
    assert identity.purge_expired_images() == 0


def test_image_retention_handles_aware_timestamps(app, monkeypatch):
    from unittest.mock import Mock

    app.config["FACE_IMAGE_RETENTION_DAYS"] = 5
    row = SimpleNamespace(
        created_at=datetime.now(timezone.utc), image_path="recent.jpg"
    )
    query = Mock()
    query.filter.return_value.all.return_value = [row]
    monkeypatch.setattr(
        identity,
        "FaceData",
        SimpleNamespace(query=query, image_path=FaceData.image_path),
    )
    assert identity.purge_expired_images() == 0 and row.image_path == "recent.jpg"


def test_best_effort_image_errors_and_strict_cleanup(app, tmp_path, monkeypatch):
    from pathlib import Path
    import cv2

    app.config["UPLOAD_FOLDER"] = str(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(cv2, "imwrite", fail)
    assert (
        identity._store_image(np.ones((8, 8, 3)), SimpleNamespace(bbox=(2, 2, 6, 6)))
        is None
    )
    monkeypatch.setattr(Path, "is_file", lambda path: True)
    monkeypatch.setattr(Path, "unlink", fail)
    row = SimpleNamespace(image_path="synthetic.jpg")
    identity._delete_image(row)  # best effort must not block the caller
    with pytest.raises(OSError, match="synthetic disk failure"):
        identity._delete_image(row, strict=True)


def test_dummy_password_work_cannot_break_authentication(monkeypatch):
    def fail(*args):
        raise ValueError("synthetic hash failure")

    monkeypatch.setattr("werkzeug.security.check_password_hash", fail)
    assert auth._burn_cycles("synthetic") is None
