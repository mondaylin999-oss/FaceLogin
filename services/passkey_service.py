"""WebAuthn passkey registration, verification and credential management."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from typing import Any

try:
    from webauthn import (
        base64url_to_bytes,
        generate_authentication_options,
        generate_registration_options,
        verify_authentication_response,
        verify_registration_response,
    )
    from webauthn.helpers import options_to_json_dict
    from webauthn.helpers.exceptions import (
        InvalidAuthenticationResponse,
        InvalidRegistrationResponse,
    )
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )
except (
    ModuleNotFoundError
):  # pragma: no cover - exercised only when optional dependency is absent
    base64url_to_bytes = None
    generate_authentication_options = None
    generate_registration_options = None
    verify_authentication_response = None
    verify_registration_response = None
    options_to_json_dict = None
    InvalidAuthenticationResponse = InvalidRegistrationResponse = Exception
    AuthenticatorSelectionCriteria = PublicKeyCredentialDescriptor = (
        ResidentKeyRequirement
    ) = UserVerificationRequirement = None

from sqlalchemy.exc import IntegrityError

from extensions import db
from models.passkey_credential import PasskeyCredential
from models.user import User


class PasskeyError(Exception):
    def __init__(self, message: str, code: str = "passkey_failed", status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def ensure_webauthn_available() -> None:
    if generate_registration_options is None or generate_authentication_options is None:
        raise PasskeyError(
            "Passkey support is unavailable because the optional 'webauthn' package is not installed.",
            "passkey_unavailable",
            503,
        )


def ensure_user_handle(user: User) -> bytes:
    if user.webauthn_user_handle is None:
        user.webauthn_user_handle = secrets.token_bytes(32)
        db.session.commit()
    return bytes(user.webauthn_user_handle)


def registration_options(user: User, *, rp_id: str, rp_name: str, timeout_ms: int):
    ensure_webauthn_available()
    existing = PasskeyCredential.query.filter_by(user_id=user.id, rp_id=rp_id).all()
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=rp_name,
        user_id=ensure_user_handle(user),
        user_name=user.username,
        user_display_name=user.username,
        timeout=timeout_ms,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=bytes(item.credential_id))
            for item in existing
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            require_resident_key=True,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    return options, options_to_json_dict(options)


def register_credential(
    user: User,
    credential_payload: dict[str, Any],
    *,
    expected_challenge: bytes,
    rp_id: str,
    expected_origins: str | list[str],
    name: str,
) -> PasskeyCredential:
    ensure_webauthn_available()
    try:
        verified = verify_registration_response(
            credential=credential_payload,
            expected_challenge=expected_challenge,
            expected_rp_id=rp_id,
            expected_origin=expected_origins,
            require_user_verification=True,
        )
    except (InvalidRegistrationResponse, ValueError, TypeError) as exc:
        raise PasskeyError(
            "The passkey could not be verified. Please try again.", "invalid_passkey"
        ) from exc

    if PasskeyCredential.query.filter_by(credential_id=verified.credential_id).first():
        raise PasskeyError(
            "That passkey is already registered.", "duplicate_passkey", 409
        )

    transports = credential_payload.get("response", {}).get("transports", [])
    if not isinstance(transports, list):
        transports = []
    clean_name = " ".join((name or "Passkey").split())[:80] or "Passkey"
    item = PasskeyCredential(
        user_id=user.id,
        credential_id=verified.credential_id,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count,
        rp_id=rp_id,
        name=clean_name,
        transports=json.dumps([str(value)[:32] for value in transports[:8]])[:255],
        device_type=getattr(
            verified.credential_device_type,
            "value",
            str(verified.credential_device_type),
        ),
        backed_up=bool(verified.credential_backed_up),
    )
    db.session.add(item)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise PasskeyError(
            "That passkey is already registered.", "duplicate_passkey", 409
        ) from exc
    return item


def authentication_options(*, rp_id: str, timeout_ms: int):
    ensure_webauthn_available()
    options = generate_authentication_options(
        rp_id=rp_id,
        timeout=timeout_ms,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return options, options_to_json_dict(options)


def authenticate(
    credential_payload: dict[str, Any],
    *,
    expected_challenge: bytes,
    rp_id: str,
    expected_origins: str | list[str],
) -> tuple[User, PasskeyCredential]:
    ensure_webauthn_available()
    encoded_id = credential_payload.get("rawId") or credential_payload.get("id")
    if not isinstance(encoded_id, str):
        raise PasskeyError("The passkey response was incomplete.", "invalid_passkey")
    try:
        credential_id = base64url_to_bytes(encoded_id)
    except Exception as exc:
        raise PasskeyError(
            "The passkey response was invalid.", "invalid_passkey"
        ) from exc

    item = PasskeyCredential.query.filter_by(
        credential_id=credential_id, rp_id=rp_id
    ).first()
    if item is None:
        raise PasskeyError(
            "That passkey is not registered here.", "unknown_passkey", 401
        )

    try:
        verified = verify_authentication_response(
            credential=credential_payload,
            expected_challenge=expected_challenge,
            expected_rp_id=rp_id,
            expected_origin=expected_origins,
            credential_public_key=bytes(item.public_key),
            credential_current_sign_count=int(item.sign_count),
            require_user_verification=True,
        )
    except (InvalidAuthenticationResponse, ValueError, TypeError) as exc:
        raise PasskeyError(
            "The passkey could not be verified. Please try another sign-in method.",
            "invalid_passkey",
            401,
        ) from exc

    user = item.user
    if user is None or not user.is_active:
        raise PasskeyError("This account is not available.", "account_unavailable", 401)

    item.sign_count = verified.new_sign_count
    item.device_type = getattr(
        verified.credential_device_type, "value", str(verified.credential_device_type)
    )
    item.backed_up = bool(verified.credential_backed_up)
    item.last_used_at = datetime.now(timezone.utc)
    db.session.commit()
    return user, item


def delete_credential(user: User, credential_id: int) -> bool:
    item = PasskeyCredential.query.filter_by(id=credential_id, user_id=user.id).first()
    if item is None:
        return False
    db.session.delete(item)
    db.session.commit()
    return True
