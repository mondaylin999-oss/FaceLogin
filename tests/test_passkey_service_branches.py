"""Test service decisions without a real authenticator or private key material.

Only the cryptographic verifier is stubbed: validation, ownership, persistence,
counter updates and error translation are real. This is not a crypto conformance
test or an end-to-end WebAuthn ceremony.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from models.passkey_credential import PasskeyCredential
from services import passkey_service as service

PARAMS = {
    "expected_challenge": b"synthetic-challenge",
    "rp_id": "localhost",
    "expected_origins": "http://localhost",
}


@pytest.fixture
def verified_registration(monkeypatch):
    result = SimpleNamespace(
        credential_id=b"synthetic-id",
        credential_public_key=b"synthetic-public-key",
        sign_count=1,
        credential_device_type=SimpleNamespace(value="single_device"),
        credential_backed_up=False,
    )
    captured = []

    def verify(**kwargs):
        captured.append(kwargs)
        return result

    monkeypatch.setattr(service, "verify_registration_response", verify)
    return result, captured


@pytest.fixture
def credential(db, make_user):
    user = make_user()
    item = PasskeyCredential(
        user_id=user.id,
        credential_id=b"synthetic-id",
        public_key=b"synthetic-public-key",
        sign_count=1,
        rp_id="localhost",
        name="Synthetic device",
    )
    db.session.add(item)
    db.session.commit()
    return user, item


@pytest.mark.parametrize(
    "dependency", ["generate_registration_options", "generate_authentication_options"]
)
def test_missing_webauthn_dependency(monkeypatch, dependency):
    monkeypatch.setattr(service, dependency, None)
    with pytest.raises(service.PasskeyError) as raised:
        service.ensure_webauthn_available()
    assert raised.value.code == "passkey_unavailable" and raised.value.status == 503


def test_user_handle_is_stable_and_options_exclude_existing_credentials(credential):
    user, item = credential
    handle = service.ensure_user_handle(user)
    assert len(handle) == 32 and service.ensure_user_handle(user) == handle
    _, payload = service.registration_options(
        user, rp_id="localhost", rp_name="Synthetic", timeout_ms=5000
    )
    assert len(payload["excludeCredentials"]) == 1
    assert payload["authenticatorSelection"]["userVerification"] == "required"


@pytest.mark.parametrize(
    "transports,name,expected",
    [
        (["internal", "usb"], "  My   device  ", "My device"),
        ("invalid", "", "Passkey"),
        ([], "   ", "Passkey"),
    ],
)
def test_registration_persists_only_verified_fields(
    make_user, verified_registration, transports, name, expected
):
    verified, calls = verified_registration
    user = make_user()
    item = service.register_credential(
        user, {"response": {"transports": transports}}, name=name, **PARAMS
    )
    assert item.user_id == user.id and item.name == expected
    assert (
        item.credential_id == verified.credential_id
        and item.public_key == verified.credential_public_key
    )
    assert item.sign_count == 1 and not item.backed_up
    assert item.transports == (
        '["internal", "usb"]' if isinstance(transports, list) and transports else "[]"
    )
    assert calls[0]["require_user_verification"] is True
    for key, value in PARAMS.items():
        assert (
            calls[0][
                (
                    "expected_rp_id"
                    if key == "rp_id"
                    else "expected_origin" if key == "expected_origins" else key
                )
            ]
            == value
        )


@pytest.mark.parametrize(
    "error",
    [
        ValueError("synthetic"),
        TypeError("synthetic"),
        service.InvalidRegistrationResponse("synthetic"),
    ],
)
def test_registration_verification_errors_are_safe(make_user, monkeypatch, error):
    def reject(**kwargs):
        raise error

    monkeypatch.setattr(service, "verify_registration_response", reject)
    with pytest.raises(service.PasskeyError) as raised:
        service.register_credential(make_user(), {}, name="Synthetic", **PARAMS)
    assert raised.value.code == "invalid_passkey"
    assert "synthetic" not in raised.value.message
    assert PasskeyCredential.query.count() == 0


def test_registration_rejects_duplicate_before_write(credential, verified_registration):
    user, item = credential
    with pytest.raises(service.PasskeyError) as raised:
        service.register_credential(user, {}, name="Synthetic", **PARAMS)
    assert raised.value.code == "duplicate_passkey" and raised.value.status == 409
    assert PasskeyCredential.query.count() == 1


def test_registration_unique_constraint_failure_rolls_back(
    db, make_user, verified_registration, monkeypatch
):
    user = make_user()

    def fail():
        raise IntegrityError("synthetic", {}, Exception("synthetic"))

    monkeypatch.setattr(db.session, "commit", fail)
    with pytest.raises(service.PasskeyError) as raised:
        service.register_credential(user, {}, name="Synthetic", **PARAMS)
    assert (
        raised.value.code == "duplicate_passkey"
        and PasskeyCredential.query.count() == 0
    )


@pytest.mark.parametrize(
    "payload,code",
    [
        ({}, "invalid_passkey"),
        ({"id": 123}, "invalid_passkey"),
        ({"id": "dW5rbm93bg"}, "unknown_passkey"),
    ],
)
def test_authentication_missing_or_unknown_id(app, payload, code):
    with pytest.raises(service.PasskeyError) as raised:
        service.authenticate(payload, **PARAMS)
    assert raised.value.code == code


def test_authentication_invalid_encoding(monkeypatch):
    def fail(encoded):
        raise ValueError("synthetic")

    monkeypatch.setattr(service, "base64url_to_bytes", fail)
    with pytest.raises(service.PasskeyError) as raised:
        service.authenticate({"rawId": "synthetic"}, **PARAMS)
    assert raised.value.code == "invalid_passkey"


@pytest.mark.parametrize("disabled", [False, True])
def test_authentication_verifies_policy_and_updates_counter(
    credential, db, monkeypatch, disabled
):
    user, item = credential
    user.is_active = not disabled
    db.session.commit()
    calls = []
    monkeypatch.setattr(service, "base64url_to_bytes", lambda value: item.credential_id)

    def verify(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            new_sign_count=2,
            credential_device_type=SimpleNamespace(value="multi_device"),
            credential_backed_up=True,
        )

    monkeypatch.setattr(service, "verify_authentication_response", verify)
    if disabled:
        with pytest.raises(service.PasskeyError) as raised:
            service.authenticate({"rawId": "synthetic"}, **PARAMS)
        assert raised.value.code == "account_unavailable"
        assert item.sign_count == 1 and item.last_used_at is None
    else:
        assert service.authenticate({"rawId": "synthetic"}, **PARAMS) == (user, item)
        db.session.refresh(item)
        assert item.sign_count == 2 and item.last_used_at is not None
        assert item.device_type == "multi_device" and item.backed_up
    assert calls[0]["require_user_verification"] is True
    assert calls[0]["credential_current_sign_count"] == 1
    assert calls[0]["expected_rp_id"] == "localhost"
    assert calls[0]["expected_origin"] == PARAMS["expected_origins"]
    assert calls[0]["expected_challenge"] == PARAMS["expected_challenge"]


@pytest.mark.parametrize(
    "error",
    [
        ValueError("synthetic"),
        TypeError("synthetic"),
        service.InvalidAuthenticationResponse("synthetic"),
    ],
)
def test_authentication_verification_errors_do_not_update_counter(
    credential, monkeypatch, error
):
    user, item = credential
    monkeypatch.setattr(service, "base64url_to_bytes", lambda value: item.credential_id)

    def reject(**kwargs):
        raise error

    monkeypatch.setattr(service, "verify_authentication_response", reject)
    with pytest.raises(service.PasskeyError) as raised:
        service.authenticate({"id": "synthetic"}, **PARAMS)
    assert raised.value.code == "invalid_passkey" and raised.value.status == 401
    assert item.sign_count == 1 and item.last_used_at is None
