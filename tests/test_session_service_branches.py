"""Direct session-service edge cases, revocation, and coarse metadata contracts."""

from datetime import datetime, timedelta, timezone

import pytest
from flask import session

from services import session_service as service


@pytest.mark.parametrize(
    "agent,expected",
    [
        (None, "Browser on unknown device"),
        ("Edg/ Windows", "Edge on Windows"),
        ("Firefox/ Linux", "Firefox on Linux"),
        ("CriOS/ iPhone", "Chrome on iPhone"),
        ("Safari/ iPad", "Safari on iPad"),
        ("Chrome/ Android", "Chrome on Android"),
        ("Safari/ Macintosh", "Safari on macOS"),
        ("Safari/ Mac OS", "Safari on macOS"),
    ],
)
def test_device_labels_do_not_expose_raw_user_agent(agent, expected):
    assert service._device_label(agent) == expected


@pytest.mark.parametrize(
    "address,expected",
    [
        (None, "Network unavailable"),
        ("invalid", "Network unavailable"),
        ("127.0.0.1", "Local network"),
        ("::1", "Local network"),
        ("192.0.2.123", "192.0.2.0/24"),
        ("2001:db8::abcd", "2001:db8::/64"),
        ("fe80::abcd%test", "fe80::/64"),
    ],
)
def test_network_labels_mask_host_bits(address, expected):
    assert service._approximate_network(address) == expected


def test_utc_normalization_and_positive_timeout(app):
    naive = datetime(2026, 1, 1)
    assert service._as_utc(naive) == naive.replace(tzinfo=timezone.utc)
    offset = timezone(timedelta(hours=6, minutes=30))
    assert service._as_utc(naive.replace(tzinfo=offset)) == datetime(
        2025, 12, 31, 17, 30, tzinfo=timezone.utc
    )
    app.config["SESSION_IDLE_TIMEOUT_MINUTES"] = -1
    assert service._timeout("SESSION_IDLE_TIMEOUT_MINUTES") == timedelta(minutes=1)


def test_create_session_rotates_unrevoked_previous(app, db, make_user):
    user = make_user()
    with app.test_request_context("/login"):
        first = service.create_session(user)
        second = service.create_session(user)
        assert first.is_revoked and first.revocation_reason == "rotated"
        assert second.id != first.id and service.current_session_record() == second
        assert second.token_hash != session[service.SESSION_TOKEN_KEY]
        second.is_revoked = True
        second.revocation_reason = "preserved"
        db.session.commit()
        service.create_session(user)
        assert second.revocation_reason == "preserved"


def test_bulk_revoke_without_current_session_and_noop(app, make_user):
    user = make_user()
    with app.test_request_context("/login"):
        assert service.revoke_all_other_sessions(user) == 0
        record = service.create_session(user)
        session.clear()
        assert service.revoke_all_other_sessions(user) == 1
        assert record.is_revoked and record.revocation_reason == "revoked_by_user"
        assert service.revoke_all_other_sessions(user) == 0
        assert service.revoke_other_session(user, record.id) == "not_found"


def test_current_revocation_missing_and_idempotent(app, make_user):
    user = make_user()
    with app.test_request_context("/login"):
        assert not service.revoke_current_session()
        record = service.create_session(user)
        token = session[service.SESSION_TOKEN_KEY]
        assert service.revoke_current_session("x" * 100)
        assert record.revocation_reason == "x" * 80
        assert service.SESSION_TOKEN_KEY not in session
        session[service.SESSION_TOKEN_KEY] = token
        assert service.revoke_current_session("changed")
        assert record.revocation_reason == "x" * 80


@pytest.mark.parametrize("token", [None, "", 123, "unknown"])
def test_missing_and_unknown_tokens(app, token):
    with app.test_request_context("/login"):
        session[service.SESSION_TOKEN_KEY] = token
        assert service.current_session_record() is None


def test_validation_rejects_other_owner_and_unknown_record(app, make_user):
    user, other = make_user(), make_user("other")
    with app.test_request_context("/login"):
        service.create_session(other)
        assert not service.validate_and_touch(user)
        session[service.SESSION_TOKEN_KEY] = "unknown"
        assert not service.validate_and_touch(user)


def test_rotation_keeps_existing_revocation_and_rejects_inactive_login(
    app, db, make_user, monkeypatch
):
    user = make_user()
    with app.test_request_context("/login"):
        old = service.create_session(user)
        old.is_revoked = True
        old.revocation_reason = "preserved"
        db.session.commit()
        service.rotate_authenticated_session(user)
        assert old.revocation_reason == "preserved"
        assert session["_user_id"] == str(user.id)
        session.clear()
        monkeypatch.setattr(service, "login_user", lambda *args, **kwargs: False)
        with pytest.raises(RuntimeError, match="inactive account"):
            service.rotate_authenticated_session(user)
        assert "_user_id" not in session and service.SESSION_TOKEN_KEY not in session


def test_activity_throttle_skips_then_persists_at_boundary(
    app, db, make_user, monkeypatch
):
    user = make_user()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    app.config.update(SESSION_ACTIVITY_UPDATE_SECONDS=60)
    monkeypatch.setattr(service, "_utcnow", lambda: now)
    with app.test_request_context("/login"):
        record = service.create_session(user)
        record.last_activity_at = now - timedelta(seconds=59)
        db.session.commit()
        assert service.validate_and_touch(user)
        assert service._as_utc(record.last_activity_at) == now - timedelta(seconds=59)
        record.last_activity_at = now - timedelta(seconds=60)
        db.session.commit()
        assert service.validate_and_touch(user)
        assert service._as_utc(record.last_activity_at) == now


def test_bulk_revocation_without_current_keeps_other_owner(app, db, make_user):
    user, other = make_user(), make_user("other")
    with app.test_request_context("/login"):
        theirs = service.create_session(other)
        session.clear()
        assert service.revoke_other_session(user, theirs.id) == "not_found"
        assert service.revoke_all_other_sessions(user) == 0
        assert not theirs.is_revoked
        session.clear()
        assert service.active_sessions_for_user(user) == []


def test_revoke_owned_record_without_current_cookie(app, make_user):
    user = make_user()
    with app.test_request_context("/login"):
        record = service.create_session(user)
        session.clear()
        assert service.revoke_other_session(user, record.id) == "revoked"
        assert record.is_revoked
