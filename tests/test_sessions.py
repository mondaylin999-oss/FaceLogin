"""Database-backed session creation, activity, and revocation."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from models.security_event import SecurityEvent
from models.session_record import SessionRecord
from services.session_service import SESSION_TOKEN_KEY
from tests.conftest import make_embedding


def _login(
    client,
    user_agent: str = "FaceLogin Test Browser",
    ip_address: str = "203.0.113.42",
):
    return client.post(
        "/login",
        data={"username": "alice", "password": "Str0ngPass!1"},
        headers={"User-Agent": user_agent},
        environ_overrides={"REMOTE_ADDR": ip_address},
        follow_redirects=False,
    )


def test_password_login_creates_hashed_session_record(client, make_user):
    user = make_user("alice")
    fixed_token = "attacker-controlled-session-token"
    with client.session_transaction() as browser_session:
        browser_session[SESSION_TOKEN_KEY] = fixed_token
        browser_session["attacker_supplied_state"] = "must-not-survive"
    response = _login(client)
    assert response.status_code == 302

    record = SessionRecord.query.one()
    assert record.user_id == user.id
    assert record.ip_address == "203.0.113.42"
    assert record.user_agent == "FaceLogin Test Browser"
    assert record.created_at is not None
    assert record.last_activity_at is not None
    assert record.is_revoked is False

    with client.session_transaction() as browser_session:
        raw_token = browser_session[SESSION_TOKEN_KEY]
        assert "attacker_supplied_state" not in browser_session
        assert browser_session.get("_user_id") == str(user.id)
    assert raw_token != fixed_token
    assert record.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
    assert raw_token != record.token_hash
    assert raw_token not in repr(record.to_safe_dict())
    assert "token_hash" not in record.to_safe_dict()


def test_authenticated_request_updates_activity_and_metadata(
    app, client, make_user, db
):
    make_user("alice")
    _login(client)
    record = SessionRecord.query.one()
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    record.last_activity_at = old
    db.session.commit()
    app.config["SESSION_ACTIVITY_UPDATE_SECONDS"] = 0

    response = client.get(
        "/dashboard",
        headers={"User-Agent": "Updated Browser"},
        environ_overrides={"REMOTE_ADDR": "198.51.100.7"},
    )
    assert response.status_code == 200
    db.session.refresh(record)
    assert record.last_activity_at.replace(tzinfo=timezone.utc) > old
    assert record.ip_address == "198.51.100.7"
    assert record.user_agent == "Updated Browser"


def test_logout_revokes_session(client, make_user, db):
    make_user("alice")
    _login(client)
    record = SessionRecord.query.one()

    response = client.post("/logout", follow_redirects=False)
    assert response.status_code == 302
    db.session.refresh(record)
    assert record.is_revoked is True
    assert record.revoked_at is not None
    assert record.revocation_reason == "logout"
    with client.session_transaction() as browser_session:
        assert SESSION_TOKEN_KEY not in browser_session


def test_revoking_another_session_creates_security_event(app, client, make_user, db):
    user = make_user("alice")
    _login(client)
    other_client = app.test_client()
    _login(other_client)
    other_record = _record_for_client(other_client)

    response = client.post(f"/sessions/{other_record.id}/revoke", follow_redirects=True)
    assert response.status_code == 200
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="session_revoked"
    ).one()
    assert event.details == "revoked_by_user"


def test_database_revocation_invalidates_signed_login_cookie(client, make_user, db):
    make_user("alice")
    _login(client)
    record = SessionRecord.query.one()
    record.is_revoked = True
    record.revoked_at = datetime.now(timezone.utc)
    record.revocation_reason = "security_review"
    db.session.commit()

    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    with client.session_transaction() as browser_session:
        assert SESSION_TOKEN_KEY not in browser_session


def test_legacy_login_cookie_is_upgraded(client, make_user, db):
    user = make_user("alice")
    _login(client)
    SessionRecord.query.delete()
    db.session.commit()
    with client.session_transaction() as browser_session:
        browser_session.pop(SESSION_TOKEN_KEY, None)

    response = client.get("/dashboard")
    assert response.status_code == 200
    assert SessionRecord.query.filter_by(user_id=user.id, is_revoked=False).count() == 1
    with client.session_transaction() as browser_session:
        assert browser_session.get(SESSION_TOKEN_KEY)


def _record_for_client(client):
    with client.session_transaction() as browser_session:
        raw_token = browser_session[SESSION_TOKEN_KEY]
    return SessionRecord.query.filter_by(
        token_hash=hashlib.sha256(raw_token.encode()).hexdigest()
    ).one()


def test_session_page_identifies_current_and_minimizes_metadata(app, client, make_user):
    make_user("alice")
    chrome_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"
    )
    _login(client, chrome_ua, "203.0.113.42")
    other_client = app.test_client()
    _login(
        other_client,
        "Mozilla/5.0 (iPhone) Version/18.0 Mobile Safari/604.1",
        "198.51.100.19",
    )

    response = client.get("/sessions")
    assert response.status_code == 200
    assert response.data.count(b"Current session") == 1
    assert b"Chrome on Windows" in response.data
    assert b"Safari on iPhone" in response.data
    assert b"203.0.113.0/24" in response.data
    assert b"203.0.113.42" not in response.data
    assert chrome_ua.encode() not in response.data
    assert b"token_hash" not in response.data


def test_user_can_revoke_another_session(app, client, make_user, db):
    make_user("alice")
    _login(client)
    other_client = app.test_client()
    _login(other_client)
    other_record = _record_for_client(other_client)

    response = client.post(f"/sessions/{other_record.id}/revoke", follow_redirects=True)
    assert response.status_code == 200
    assert b"session has been signed out" in response.data
    db.session.refresh(other_record)
    assert other_record.is_revoked is True
    assert other_record.revocation_reason == "revoked_by_user"
    assert other_client.get("/dashboard").status_code == 302


def test_user_cannot_revoke_current_or_another_users_session(client, make_user, db):
    alice = make_user("alice")
    bob = make_user("bob")
    _login(client)
    current = _record_for_client(client)
    bobs_record = SessionRecord(user_id=bob.id, token_hash="b" * 64)
    db.session.add(bobs_record)
    db.session.commit()

    response = client.post(f"/sessions/{current.id}/revoke", follow_redirects=True)
    assert b"Use Sign out" in response.data
    db.session.refresh(current)
    assert current.user_id == alice.id
    assert current.is_revoked is False

    response = client.post(f"/sessions/{bobs_record.id}/revoke", follow_redirects=True)
    assert b"not found or was already revoked" in response.data
    db.session.refresh(bobs_record)
    assert bobs_record.is_revoked is False


def test_revoke_all_other_sessions_keeps_current(app, client, make_user, db):
    make_user("alice")
    _login(client)
    current = _record_for_client(client)
    second = app.test_client()
    third = app.test_client()
    _login(second)
    _login(third)

    response = client.post("/sessions/revoke-others", follow_redirects=True)
    assert b"Signed out 2 other sessions" in response.data
    db.session.refresh(current)
    assert current.is_revoked is False
    assert SessionRecord.query.filter_by(is_revoked=True).count() == 2


def test_expired_session_is_not_listed_as_active(client, make_user, db):
    user = make_user("alice")
    _login(client)
    stale = SessionRecord(
        user_id=user.id,
        token_hash="c" * 64,
        created_at=datetime.now(timezone.utc) - timedelta(days=2),
        last_activity_at=datetime.now(timezone.utc) - timedelta(days=2),
        user_agent="Secret Stale Browser/99.7",
        ip_address="192.0.2.55",
    )
    db.session.add(stale)
    db.session.commit()

    response = client.get("/sessions")
    assert response.status_code == 200
    assert b"Secret Stale Browser" not in response.data
    assert b"192.0.2.0/24" not in response.data


def test_password_change_rotates_identifier_and_revokes_all_other_sessions(
    app, client, make_user, db
):
    user = make_user("alice")
    _login(client)
    old_record = _record_for_client(client)
    other_client = app.test_client()
    _login(other_client)
    other_record = _record_for_client(other_client)
    stale_record = SessionRecord(
        user_id=user.id,
        token_hash="d" * 64,
        created_at=datetime.now(timezone.utc) - timedelta(days=2),
        last_activity_at=datetime.now(timezone.utc) - timedelta(days=2),
    )
    db.session.add(stale_record)
    db.session.commit()
    with client.session_transaction() as browser_session:
        old_token = browser_session[SESSION_TOKEN_KEY]

    response = client.post(
        "/profile/password",
        data={
            "current_password": "Str0ngPass!1",
            "new_password": "BrandNew!9",
            "confirm_password": "BrandNew!9",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    with client.session_transaction() as browser_session:
        assert browser_session[SESSION_TOKEN_KEY] != old_token
        assert browser_session.get("_user_id") is not None

    db.session.refresh(old_record)
    assert old_record.is_revoked is True
    assert old_record.revocation_reason == "password_changed"
    db.session.refresh(other_record)
    assert other_record.is_revoked is True
    assert other_record.revocation_reason == "password_changed"
    db.session.refresh(stale_record)
    assert stale_record.is_revoked is True
    assert stale_record.revocation_reason == "password_changed"
    assert SessionRecord.query.filter_by(is_revoked=False).count() == 1
    assert client.get("/dashboard").status_code == 200
    assert other_client.get("/dashboard", follow_redirects=False).status_code == 302


def test_face_enrollment_rotates_identifier(client, logged_in, enrol, db):
    logged_in("alice")
    old_record = _record_for_client(client)
    with client.session_transaction() as browser_session:
        old_token = browser_session[SESSION_TOKEN_KEY]

    enrol(make_embedding(211))

    with client.session_transaction() as browser_session:
        assert browser_session[SESSION_TOKEN_KEY] != old_token
    db.session.refresh(old_record)
    assert old_record.is_revoked is True
    assert old_record.revocation_reason == "face_enrollment"
    assert SessionRecord.query.filter_by(is_revoked=False).count() == 1


def test_idle_timeout_revokes_session_and_requires_login(app, client, make_user, db):
    user = make_user("alice")
    app.config.update(
        SESSION_IDLE_TIMEOUT_MINUTES=10,
        SESSION_ABSOLUTE_TIMEOUT_MINUTES=120,
    )
    _login(client)
    record = _record_for_client(client)
    record.created_at = datetime.now(timezone.utc) - timedelta(minutes=30)
    record.last_activity_at = datetime.now(timezone.utc) - timedelta(minutes=11)
    db.session.commit()

    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    db.session.refresh(record)
    assert record.is_revoked is True
    assert record.revocation_reason == "idle_timeout"
    assert record.revoked_at is not None
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="session_revoked"
    ).one()
    assert event.details == "idle_timeout"
    with client.session_transaction() as browser_session:
        assert SESSION_TOKEN_KEY not in browser_session


def test_absolute_timeout_wins_even_with_recent_activity(app, client, make_user, db):
    make_user("alice")
    app.config.update(
        SESSION_IDLE_TIMEOUT_MINUTES=30,
        SESSION_ABSOLUTE_TIMEOUT_MINUTES=60,
    )
    _login(client)
    record = _record_for_client(client)
    record.created_at = datetime.now(timezone.utc) - timedelta(minutes=61)
    record.last_activity_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.session.commit()

    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 302
    db.session.refresh(record)
    assert record.is_revoked is True
    assert record.revocation_reason == "absolute_timeout"


def test_session_inside_both_timeouts_remains_authenticated(app, client, make_user, db):
    make_user("alice")
    app.config.update(
        SESSION_IDLE_TIMEOUT_MINUTES=10,
        SESSION_ABSOLUTE_TIMEOUT_MINUTES=60,
        SESSION_ACTIVITY_UPDATE_SECONDS=3600,
    )
    _login(client)
    record = _record_for_client(client)
    record.created_at = datetime.now(timezone.utc) - timedelta(minutes=59)
    record.last_activity_at = datetime.now(timezone.utc) - timedelta(minutes=9)
    db.session.commit()

    response = client.get("/dashboard")
    assert response.status_code == 200
    db.session.refresh(record)
    assert record.is_revoked is False


def test_activity_throttle_cannot_outlast_idle_timeout(app, client, make_user, db):
    make_user("alice")
    app.config.update(
        SESSION_IDLE_TIMEOUT_MINUTES=1,
        SESSION_ABSOLUTE_TIMEOUT_MINUTES=60,
        SESSION_ACTIVITY_UPDATE_SECONDS=3600,
    )
    _login(client)
    record = _record_for_client(client)
    previous_activity = datetime.now(timezone.utc) - timedelta(seconds=40)
    record.last_activity_at = previous_activity
    db.session.commit()

    assert client.get("/dashboard").status_code == 200
    db.session.refresh(record)
    refreshed = record.last_activity_at.replace(tzinfo=timezone.utc)
    assert refreshed > previous_activity
