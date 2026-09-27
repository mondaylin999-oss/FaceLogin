"""WebAuthn passkey registration, authentication and management routes."""

from __future__ import annotations

import time

from flask import Blueprint, current_app, request, session, url_for
from flask_login import current_user, login_required
from webauthn import base64url_to_bytes
from webauthn.helpers import bytes_to_base64url

from extensions import limiter
from models.login_log import LoginMethod
from services import auth_service, login_service, passkey_service, session_service
from services.security_event_service import record_security_event
from utils.responses import fail, ok

bp = Blueprint("passkey", __name__)

_REGISTER_SESSION_KEY = "passkey_registration"
_LOGIN_SESSION_KEY = "passkey_authentication"


def _login_limit() -> str:
    return current_app.config["RATELIMIT_LOGIN"]


def _rp_id() -> str:
    configured = str(current_app.config.get("WEBAUTHN_RP_ID", "")).strip().lower()
    return configured or request.host.split(":", 1)[0].lower()


def _expected_origins() -> str | list[str]:
    configured = str(current_app.config.get("WEBAUTHN_ORIGINS", "")).strip()
    if configured:
        values = [
            value.strip().rstrip("/")
            for value in configured.split(",")
            if value.strip()
        ]
        return values[0] if len(values) == 1 else values
    return request.host_url.rstrip("/")


def _remember(key: str, challenge: bytes, **values) -> None:
    session[key] = {
        "challenge": bytes_to_base64url(challenge),
        "issued_at": time.time(),
        "rp_id": _rp_id(),
        **values,
    }


def _consume(key: str) -> tuple[dict | None, tuple | None]:
    ceremony = session.pop(key, None)
    if not isinstance(ceremony, dict):
        return None, fail(
            "This passkey request expired. Please start again.",
            code="expired_challenge",
        )
    timeout = int(current_app.config["WEBAUTHN_TIMEOUT_MS"]) / 1000
    if time.time() - float(ceremony.get("issued_at", 0)) > timeout:
        return None, fail(
            "This passkey request expired. Please start again.",
            code="expired_challenge",
        )
    if ceremony.get("rp_id") != _rp_id():
        return None, fail(
            "This passkey request belongs to another site.", code="invalid_challenge"
        )
    try:
        ceremony["challenge_bytes"] = base64url_to_bytes(ceremony["challenge"])
    except Exception:
        return None, fail(
            "This passkey request is invalid. Please start again.",
            code="invalid_challenge",
        )
    return ceremony, None


@bp.post("/api/passkey/register/options")
@login_required
@limiter.limit(_login_limit)
def register_options():
    options, public_options = passkey_service.registration_options(
        current_user,
        rp_id=_rp_id(),
        rp_name=current_app.config["WEBAUTHN_RP_NAME"],
        timeout_ms=int(current_app.config["WEBAUTHN_TIMEOUT_MS"]),
    )
    _remember(_REGISTER_SESSION_KEY, options.challenge, user_id=current_user.id)
    return ok("Passkey registration is ready.", options=public_options)


@bp.post("/api/passkey/register/complete")
@login_required
@limiter.limit(_login_limit)
def register_complete():
    ceremony, error = _consume(_REGISTER_SESSION_KEY)
    if error:
        response, _ = error
        code = (response.get_json(silent=True) or {}).get("code") or "expired_challenge"
        login_service.record_login(
            current_user, LoginMethod.PASSKEY, success=False, detail=code
        )
        record_security_event(current_user, "failed_passkey_login", details=code)
        return error
    assert ceremony is not None
    if ceremony.get("user_id") != current_user.id:
        login_service.record_login(
            current_user, LoginMethod.PASSKEY, success=False, detail="wrong_user"
        )
        record_security_event(
            current_user, "failed_passkey_login", details="wrong_user"
        )
        return fail(
            "This passkey request is not for your account.",
            status=403,
            code="wrong_user",
        )
    data = request.get_json(silent=True) or {}
    credential = data.get("credential")
    if not isinstance(credential, dict):
        login_service.record_login(
            current_user,
            LoginMethod.PASSKEY,
            success=False,
            detail="missing_credential",
        )
        record_security_event(
            current_user, "failed_passkey_login", details="missing_credential"
        )
        return fail("The browser did not return a passkey.", code="missing_credential")
    try:
        item = passkey_service.register_credential(
            current_user,
            credential,
            expected_challenge=ceremony["challenge_bytes"],
            rp_id=_rp_id(),
            expected_origins=_expected_origins(),
            name=str(data.get("name", "Passkey")),
        )
    except passkey_service.PasskeyError as exc:
        login_service.record_login(
            current_user, LoginMethod.PASSKEY, success=False, detail=exc.code
        )
        record_security_event(current_user, "failed_passkey_login", details=exc.code)
        return fail(exc.message, status=exc.status, code=exc.code)
    record_security_event(
        current_user, "passkey_registered", details="passkey_registered"
    )
    return ok("Passkey added successfully.", passkey=item.to_safe_dict())


@bp.post("/api/passkey/login/options")
@limiter.limit(_login_limit)
def login_options():
    data = request.get_json(silent=True) or {}
    options, public_options = passkey_service.authentication_options(
        rp_id=_rp_id(), timeout_ms=int(current_app.config["WEBAUTHN_TIMEOUT_MS"])
    )
    target = auth_service.resolve_after_login_target(data.get("next"))
    _remember(_LOGIN_SESSION_KEY, options.challenge, next=target)
    return ok("Passkey sign-in is ready.", options=public_options)


@bp.post("/api/passkey/login/complete")
@limiter.limit(_login_limit)
def login_complete():
    ceremony, error = _consume(_LOGIN_SESSION_KEY)
    if error:
        response, _ = error
        code = (response.get_json(silent=True) or {}).get("code") or "expired_challenge"
        login_service.record_login(
            None, LoginMethod.PASSKEY, success=False, detail=code
        )
        record_security_event(None, "failed_passkey_login", details=code)
        return error
    assert ceremony is not None
    data = request.get_json(silent=True) or {}
    credential = data.get("credential")
    if not isinstance(credential, dict):
        login_service.record_login(
            None, LoginMethod.PASSKEY, success=False, detail="missing_credential"
        )
        record_security_event(
            None, "failed_passkey_login", details="missing_credential"
        )
        return fail("The browser did not return a passkey.", code="missing_credential")
    try:
        user, item = passkey_service.authenticate(
            credential,
            expected_challenge=ceremony["challenge_bytes"],
            rp_id=_rp_id(),
            expected_origins=_expected_origins(),
        )
    except passkey_service.PasskeyError as exc:
        login_service.record_login(
            None, LoginMethod.PASSKEY, success=False, detail=exc.code
        )
        record_security_event(None, "failed_passkey_login", details=exc.code)
        return fail(exc.message, status=exc.status, code=exc.code)

    session_service.rotate_authenticated_session(user, "passkey_login")
    login_service.record_login(
        user, LoginMethod.PASSKEY, detail=f"credential:{item.id}"
    )
    record_security_event(user, "login_success", details="passkey")
    return ok(
        f"Welcome back, {user.username}.",
        redirect=ceremony.get("next") or url_for("dashboard.dashboard"),
    )


@bp.post("/api/passkey/<int:credential_id>/delete")
@login_required
def delete_passkey(credential_id: int):
    data = request.get_json(silent=True) or {}
    if not current_user.check_password(str(data.get("password", ""))):
        login_service.record_login(
            current_user, LoginMethod.PASSKEY, success=False, detail="wrong_password"
        )
        record_security_event(
            current_user, "failed_passkey_login", details="wrong_password"
        )
        return fail("Your password was incorrect.", status=401, code="wrong_password")
    if not passkey_service.delete_credential(current_user, credential_id):
        login_service.record_login(
            current_user, LoginMethod.PASSKEY, success=False, detail="passkey_not_found"
        )
        record_security_event(
            current_user, "failed_passkey_login", details="passkey_not_found"
        )
        return fail("That passkey was not found.", status=404, code="passkey_not_found")
    record_security_event(current_user, "passkey_deleted", details="passkey_deleted")
    return ok("Passkey deleted.")
