"""Database-backed session creation, activity, and revocation."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from models.session_record import SessionRecord
from services.session_service import SESSION_TOKEN_KEY


def _login(client, user_agent: str = "FaceLogin Test Browser"):
    return client.post(
        "/login",
        data={"username": "alice", "password": "Str0ngPass!1"},
        headers={"User-Agent": user_agent},
        environ_overrides={"REMOTE_ADDR": "203.0.113.42"},
        follow_redirects=False,
    )


def test_password_login_creates_hashed_session_record(client, make_user):
    user = make_user("alice")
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
    assert record.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
    assert raw_token != record.token_hash
    assert raw_token not in repr(record.to_safe_dict())
    assert "token_hash" not in record.to_safe_dict()


def test_authenticated_request_updates_activity_and_metadata(app, client, make_user, db):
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
