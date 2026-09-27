"""Passkey route, persistence, audit and credential-management tests."""

from __future__ import annotations

from models.login_log import LoginLog, LoginMethod
from models.passkey_credential import PasskeyCredential
from models.security_event import SecurityEvent
from services import passkey_service


def _credential(user, db, suffix: bytes = b"one") -> PasskeyCredential:
    item = PasskeyCredential(
        user_id=user.id,
        credential_id=b"credential-" + suffix,
        public_key=b"public-key-" + suffix,
        sign_count=0,
        rp_id="localhost",
        name="Test device",
    )
    db.session.add(item)
    db.session.commit()
    return item


def test_passkey_registration_options_require_a_signed_in_user(client):
    response = client.post("/api/passkey/register/options", json={})
    assert response.status_code == 401
    assert response.get_json()["success"] is False


def test_login_page_offers_passkey_sign_in(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert b"Sign in with a passkey" in response.data


def test_passkey_registration_options_create_a_private_challenge(client, logged_in, db):
    user = logged_in()
    response = client.post("/api/passkey/register/options", json={})
    body = response.get_json()

    assert response.status_code == 200
    assert body["success"] is True
    assert body["options"]["rp"]["id"] == "localhost"
    assert body["options"]["user"]["name"] == user.username
    assert body["options"]["authenticatorSelection"]["userVerification"] == "required"
    assert body["options"]["authenticatorSelection"]["residentKey"] == "required"
    db.session.refresh(user)
    assert user.webauthn_user_handle is not None
    assert len(user.webauthn_user_handle) == 32


def test_passkey_registration_completion_persists_public_credential(
    client, logged_in, db, monkeypatch
):
    user = logged_in()
    assert client.post("/api/passkey/register/options", json={}).status_code == 200

    def fake_register(account, payload, **kwargs):
        assert account.id == user.id
        assert kwargs["expected_challenge"]
        assert kwargs["expected_origins"] == "http://localhost"
        return _credential(account, db)

    monkeypatch.setattr(passkey_service, "register_credential", fake_register)
    response = client.post(
        "/api/passkey/register/complete",
        json={"credential": {"id": "test"}, "name": "Laptop"},
    )

    assert response.status_code == 200
    assert response.get_json()["passkey"]["name"] == "Test device"
    assert PasskeyCredential.query.filter_by(user_id=user.id).count() == 1


def test_registration_challenge_is_single_use(client, logged_in):
    logged_in()
    client.post("/api/passkey/register/options", json={})
    first = client.post("/api/passkey/register/complete", json={})
    second = client.post("/api/passkey/register/complete", json={})
    assert first.status_code == 400
    assert first.get_json()["code"] == "missing_credential"
    assert second.get_json()["code"] == "expired_challenge"


def test_registration_challenge_expiry_is_audited(client, logged_in):
    user = logged_in()
    with client.session_transaction() as session:
        session["passkey_registration"] = {
            "challenge": "abc",
            "issued_at": 0,
            "rp_id": "localhost",
            "user_id": user.id,
        }

    response = client.post(
        "/api/passkey/register/complete",
        json={"credential": {"id": "test"}, "name": "Laptop"},
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == "expired_challenge"

    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_passkey_login",
        details="expired_challenge",
    ).one()
    assert event.details == "expired_challenge"


def test_missing_passkey_registration_credential_is_audited(client, logged_in):
    user = logged_in()
    client.post("/api/passkey/register/options", json={})

    response = client.post("/api/passkey/register/complete", json={})
    assert response.status_code == 400
    assert response.get_json()["code"] == "missing_credential"

    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.PASSKEY
    ).one()
    assert entry.success is False
    assert entry.detail == "missing_credential"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_passkey_login",
        details="missing_credential",
    ).one()
    assert event.details == "missing_credential"


def test_passkey_registration_failure_is_audited(client, logged_in, monkeypatch):
    user = logged_in()
    client.post("/api/passkey/register/options", json={})

    def reject(*args, **kwargs):
        raise passkey_service.PasskeyError("Could not verify.", "invalid_passkey", 401)

    monkeypatch.setattr(passkey_service, "register_credential", reject)
    response = client.post(
        "/api/passkey/register/complete",
        json={"credential": {"id": "test"}, "name": "Laptop"},
    )
    assert response.status_code == 401
    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.PASSKEY
    ).one()
    assert entry.success is False
    assert entry.detail == "invalid_passkey"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_passkey_login",
        details="invalid_passkey",
    ).one()
    assert event.details == "invalid_passkey"


def test_passkey_login_creates_session_and_audit_entry(
    client, make_user, db, monkeypatch
):
    user = make_user()
    item = _credential(user, db)
    start = client.post("/api/passkey/login/options", json={"next": "/profile"})
    assert start.status_code == 200

    def fake_authenticate(payload, **kwargs):
        assert payload["id"] == "test"
        assert kwargs["expected_challenge"]
        return user, item

    monkeypatch.setattr(passkey_service, "authenticate", fake_authenticate)
    response = client.post(
        "/api/passkey/login/complete", json={"credential": {"id": "test"}}
    )

    assert response.status_code == 200
    assert response.get_json()["redirect"] == "/profile"
    assert client.get("/profile").status_code == 200
    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.PASSKEY
    ).one()
    assert entry.success is True


def test_passkey_login_creates_security_event(client, make_user, db, monkeypatch):
    user = make_user()
    item = _credential(user, db)
    client.post("/api/passkey/login/options", json={"next": "/profile"})

    def fake_authenticate(payload, **kwargs):
        assert payload["id"] == "test"
        return user, item

    monkeypatch.setattr(passkey_service, "authenticate", fake_authenticate)
    response = client.post(
        "/api/passkey/login/complete", json={"credential": {"id": "test"}}
    )

    assert response.status_code == 200
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="login_success",
        details="passkey",
    ).one()
    assert event.details == "passkey"


def test_unknown_or_invalid_passkey_failure_is_audited(client, monkeypatch):
    client.post("/api/passkey/login/options", json={})

    def reject(*args, **kwargs):
        raise passkey_service.PasskeyError("Could not verify.", "invalid_passkey", 401)

    monkeypatch.setattr(passkey_service, "authenticate", reject)
    response = client.post(
        "/api/passkey/login/complete", json={"credential": {"id": "test"}}
    )
    assert response.status_code == 401
    entry = LoginLog.query.filter_by(login_method=LoginMethod.PASSKEY).one()
    assert entry.success is False
    assert entry.detail == "invalid_passkey"
    event = SecurityEvent.query.filter_by(event_type="failed_passkey_login").one()
    assert event.details == "invalid_passkey"


def test_expired_passkey_challenge_is_audited(client):
    client.post("/api/passkey/login/options", json={})
    with client.session_transaction() as session:
        session["passkey_authentication"] = {
            "challenge": "abc",
            "issued_at": 0,
            "rp_id": "localhost",
        }

    response = client.post(
        "/api/passkey/login/complete", json={"credential": {"id": "test"}}
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == "expired_challenge"

    event = SecurityEvent.query.filter_by(
        event_type="failed_passkey_login", details="expired_challenge"
    ).one()
    assert event.user_id is None


def test_missing_passkey_credential_is_audited(client):
    client.post("/api/passkey/login/options", json={})

    response = client.post("/api/passkey/login/complete", json={})
    assert response.status_code == 400
    assert response.get_json()["code"] == "missing_credential"

    entry = LoginLog.query.filter_by(login_method=LoginMethod.PASSKEY).one()
    assert entry.success is False
    assert entry.detail == "missing_credential"
    event = SecurityEvent.query.filter_by(
        event_type="failed_passkey_login", details="missing_credential"
    ).one()
    assert event.user_id is None


def test_wrong_user_passkey_registration_is_audited(client, logged_in, make_user, db):
    user = logged_in()
    other = make_user("bob")
    with client.session_transaction() as session:
        session["passkey_registration"] = {
            "challenge": "AQID",
            "issued_at": 9999999999,
            "rp_id": "localhost",
            "user_id": other.id,
        }

    response = client.post(
        "/api/passkey/register/complete",
        json={"credential": {"id": "test"}, "name": "Laptop"},
    )
    assert response.status_code == 403
    assert response.get_json()["code"] == "wrong_user"

    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.PASSKEY
    ).one()
    assert entry.success is False
    assert entry.detail == "wrong_user"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_passkey_login",
        details="wrong_user",
    ).one()
    assert event.details == "wrong_user"


def test_passkey_deletion_requires_password_and_ownership(
    client, logged_in, make_user, db
):
    user = logged_in()
    own = _credential(user, db, b"own")
    other = make_user("bob")
    theirs = _credential(other, db, b"theirs")

    wrong = client.post(f"/api/passkey/{own.id}/delete", json={"password": "wrong"})
    assert wrong.status_code == 401
    assert db.session.get(PasskeyCredential, own.id) is not None

    forbidden = client.post(
        f"/api/passkey/{theirs.id}/delete", json={"password": "Str0ngPass!1"}
    )
    assert forbidden.status_code == 404
    assert db.session.get(PasskeyCredential, theirs.id) is not None

    deleted = client.post(
        f"/api/passkey/{own.id}/delete", json={"password": "Str0ngPass!1"}
    )
    assert deleted.status_code == 200
    assert db.session.get(PasskeyCredential, own.id) is None
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="passkey_deleted"
    ).one()
    assert event.details == "passkey_deleted"


def test_passkey_deletion_wrong_password_is_audited(client, logged_in, db):
    user = logged_in()
    item = _credential(user, db)

    response = client.post(f"/api/passkey/{item.id}/delete", json={"password": "wrong"})
    assert response.status_code == 401
    assert response.get_json()["code"] == "wrong_password"

    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.PASSKEY
    ).one()
    assert entry.success is False
    assert entry.detail == "wrong_password"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_passkey_login",
        details="wrong_password",
    ).one()
    assert event.details == "wrong_password"


def test_passkey_deletion_of_other_users_credential_is_audited(
    client, logged_in, make_user, db
):
    user = logged_in()
    other = make_user("bob")
    item = _credential(other, db)

    response = client.post(
        f"/api/passkey/{item.id}/delete", json={"password": "Str0ngPass!1"}
    )
    assert response.status_code == 404
    assert response.get_json()["code"] == "passkey_not_found"

    entry = LoginLog.query.filter_by(
        user_id=user.id, login_method=LoginMethod.PASSKEY
    ).one()
    assert entry.success is False
    assert entry.detail == "passkey_not_found"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_passkey_login",
        details="passkey_not_found",
    ).one()
    assert event.details == "passkey_not_found"


def test_profile_lists_registered_passkeys(client, logged_in, db):
    user = logged_in()
    _credential(user, db)
    response = client.get("/profile")
    assert response.status_code == 200
    assert b"Test device" in response.data
    assert b"Add a passkey" in response.data


def test_deleting_user_cascades_to_passkeys(db, make_user):
    user = make_user()
    item = _credential(user, db)
    item_id = item.id
    db.session.delete(user)
    db.session.commit()
    assert db.session.get(PasskeyCredential, item_id) is None
