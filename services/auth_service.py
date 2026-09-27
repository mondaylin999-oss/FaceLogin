"""
Account creation and password authentication.

Every function here is transactional and never leaks which half of a
credential pair was wrong.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from extensions import db
from models.login_log import LoginMethod
from models.user import User
from services import login_service
from services.domain_models import AuthResult
from services.security_event_service import record_security_event
from utils.transactions import transactional
from utils.validators import (
    normalise_username,
    validate_password,
    validate_password_confirmation,
    validate_registration,
)

logger = logging.getLogger(__name__)

#: The single message returned for every failed password login, whatever the
#: real cause.  Telling an attacker "no such user" turns the login form into a
#: username oracle.
GENERIC_LOGIN_FAILURE = "Incorrect username or password."


def find_by_username(username: str | None) -> User | None:
    """Case-insensitive lookup. Returns None for blank input."""
    candidate = normalise_username(username or "")
    if not candidate:
        return None
    return User.query.filter(func.lower(User.username) == candidate.lower()).first()


def username_available(username: str) -> bool:
    """True when nobody has taken *username* (case-insensitively)."""
    return find_by_username(username) is None


def _record_failed_registration(code: str) -> None:
    """Audit a rejected registration attempt without revealing anything to the client."""
    record_security_event(None, "failed_registration", details=code)


def register_user(username: str, password: str, confirmation: str) -> AuthResult:
    """Validate, hash and create an account.

    The uniqueness check is done twice on purpose: once in Python for a good
    error message, and once by the database's unique index, which is the only
    check that is actually race-free.
    """
    ok, message = validate_registration(username, password, confirmation)
    if not ok:
        _record_failed_registration("invalid_input")
        return AuthResult(False, None, message, "invalid_input")

    clean = normalise_username(username)
    if not username_available(clean):
        _record_failed_registration("duplicate_username")
        return AuthResult(
            False,
            None,
            "We could not create an account with that username. Please try again.",
            "duplicate_username",
        )

    user = User(username=clean, is_active=True)
    user.set_password(password)

    try:
        with transactional("registering a user"):
            db.session.add(user)
    except IntegrityError:
        # Somebody registered the same name between the check and the commit.
        _record_failed_registration("duplicate_username")
        return AuthResult(
            False,
            None,
            "We could not create an account with that username. Please try again.",
            "duplicate_username",
        )
    except SQLAlchemyError:
        _record_failed_registration("server_error")
        return AuthResult(
            False,
            None,
            "We could not create your account right now. Please try again.",
            "server_error",
        )

    logger.info("New account created: user_id=%s", user.id)
    return AuthResult(True, user, "Account created.", "created")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _record_failed_login(user: User) -> None:
    """Increment failed attempts and enforce an exponential cooldown."""
    threshold = int(current_app.config.get("LOGIN_LOCKOUT_THRESHOLD", 5) or 0)
    if threshold <= 0:
        return

    user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
    if user.failed_login_attempts < threshold:
        db.session.add(user)
        db.session.commit()
        record_security_event(user, "failed_login", details="invalid_credentials")
        return

    base_seconds = int(current_app.config.get("LOGIN_LOCKOUT_SECONDS", 300) or 300)
    max_seconds = int(current_app.config.get("LOGIN_LOCKOUT_MAX_SECONDS", 3600) or 3600)
    multiplier = max(1, user.failed_login_attempts - threshold + 1)
    wait_seconds = min(base_seconds * (2 ** (multiplier - 1)), max_seconds)
    user.locked_until = _now_utc() + timedelta(seconds=wait_seconds)
    db.session.add(user)
    db.session.commit()
    record_security_event(
        user, "failed_login", details=f"account_locked:{wait_seconds}s"
    )


def _clear_failed_login_state(user: User) -> None:
    """Reset the account-level brute-force counters after a successful login."""
    if user.failed_login_attempts or user.locked_until:
        user.failed_login_attempts = 0
        user.locked_until = None
        db.session.add(user)
        db.session.commit()


def authenticate_password(username: str | None, password: str | None) -> AuthResult:
    """Verify a username/password pair.

    The hash is always computed, even for an unknown username, so that the
    response time does not reveal whether the account exists.
    """
    user = find_by_username(username)
    locked_until = _as_utc(user.locked_until) if user is not None else None
    if user is not None and locked_until is not None and locked_until > _now_utc():
        wait_seconds = max(1, int((locked_until - _now_utc()).total_seconds()))
        record_security_event(
            user, "failed_login", details=f"account_locked:{wait_seconds}s"
        )
        if current_app.config.get("LOGIN_LOCKOUT_REVEAL", True):
            return AuthResult(
                False,
                None,
                "This account is temporarily locked because of repeated failed attempts.",
                "account_locked",
            )
        return AuthResult(False, None, GENERIC_LOGIN_FAILURE, "account_locked")

    if user is None:
        # Constant-ish work against a throwaway hash.
        _burn_cycles(password or "")
        record_security_event(None, "failed_login", details="invalid_credentials")
        return AuthResult(False, None, GENERIC_LOGIN_FAILURE, "invalid_credentials")

    if not password or not user.check_password(password):
        _record_failed_login(user)
        locked_until = _as_utc(user.locked_until)
        if locked_until is not None and locked_until > _now_utc():
            if current_app.config.get("LOGIN_LOCKOUT_REVEAL", True):
                return AuthResult(
                    False,
                    None,
                    "This account is temporarily locked because of repeated failed attempts.",
                    "account_locked",
                )
            return AuthResult(False, None, GENERIC_LOGIN_FAILURE, "account_locked")
        return AuthResult(False, None, GENERIC_LOGIN_FAILURE, "invalid_credentials")

    if not user.is_active:
        logger.warning("Sign-in refused for disabled account user_id=%s", user.id)
        record_security_event(user, "failed_login", details="account_disabled")
        return AuthResult(
            False,
            None,
            "This account has been disabled. Please contact an administrator.",
            "account_disabled",
        )

    _clear_failed_login_state(user)
    return AuthResult(True, user, "Signed in.", "ok")


def process_password_login(username: str | None, password: str | None) -> AuthResult:
    """Domain-level login decision. The HTTP layer translates it into a response."""
    return authenticate_password(username, password)


def resolve_after_login_target(
    raw_target: str | None, *, fallback_url: str = "/dashboard"
) -> str:
    """Return a safe internal target for a post-login redirect."""
    from urllib.parse import urlparse

    from flask import has_request_context, url_for

    from utils.security import is_safe_redirect_target

    if not raw_target:
        return fallback_url

    if not has_request_context():
        parsed = urlparse(raw_target)
        if (
            parsed.scheme in ("", "http", "https")
            and not parsed.netloc
            and not raw_target.startswith("//")
        ):
            return raw_target if raw_target.startswith("/") else fallback_url
        return fallback_url

    if is_safe_redirect_target(raw_target):
        return raw_target

    return url_for("dashboard.dashboard")


def change_password(
    user: User, current_password: str, new_password: str, confirmation: str
) -> AuthResult:
    """Change a password after re-verifying the current one."""
    if not user.check_password(current_password):
        login_service.record_login(
            user, LoginMethod.PASSWORD, success=False, detail="invalid_credentials"
        )
        record_security_event(user, "failed_login", details="invalid_credentials")
        return AuthResult(
            False, None, "Your current password is incorrect.", "invalid_credentials"
        )

    ok, message = validate_password(new_password, user.username)
    if not ok:
        login_service.record_login(
            user, LoginMethod.PASSWORD, success=False, detail="invalid_input"
        )
        record_security_event(user, "failed_login", details="invalid_input")
        return AuthResult(False, None, message, "invalid_input")

    ok, message = validate_password_confirmation(new_password, confirmation)
    if not ok:
        login_service.record_login(
            user, LoginMethod.PASSWORD, success=False, detail="invalid_input"
        )
        record_security_event(user, "failed_login", details="invalid_input")
        return AuthResult(False, None, message, "invalid_input")

    if user.check_password(new_password):
        login_service.record_login(
            user, LoginMethod.PASSWORD, success=False, detail="invalid_input"
        )
        record_security_event(user, "failed_login", details="invalid_input")
        return AuthResult(
            False,
            None,
            "Your new password must be different from the current one.",
            "invalid_input",
        )

    try:
        with transactional("changing a password"):
            user.set_password(new_password)
    except SQLAlchemyError:
        return AuthResult(
            False,
            None,
            "We could not change your password right now. Please try again.",
            "server_error",
        )

    logger.info("Password changed for user_id=%s", user.id)
    record_security_event(user, "password_changed", details="password_changed")
    return AuthResult(True, user, "Your password has been changed.", "ok")


def _burn_cycles(password: str) -> None:
    """Hash *password* against a dummy value and discard the result.

    Keeps the timing of "unknown username" close to "wrong password".
    """
    from werkzeug.security import check_password_hash

    dummy = (
        "pbkdf2:sha256:600000$FaceLoginDummy$"
        "3f2f0f0f6f2b6f8d4d6a2c1e9b8a7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a09"
    )
    try:
        check_password_hash(dummy, password)
    except Exception:  # pragma: no cover - never allowed to affect the caller
        pass
