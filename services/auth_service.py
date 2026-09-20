"""
Account creation and password authentication.

Every function here is transactional and never leaks which half of a
credential pair was wrong.
"""

from __future__ import annotations

import logging
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from extensions import db
from models.user import User
from services.domain_models import AuthResult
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


def register_user(username: str, password: str, confirmation: str) -> AuthResult:
    """Validate, hash and create an account.

    The uniqueness check is done twice on purpose: once in Python for a good
    error message, and once by the database's unique index, which is the only
    check that is actually race-free.
    """
    ok, message = validate_registration(username, password, confirmation)
    if not ok:
        return AuthResult(False, None, message, "invalid_input")

    clean = normalise_username(username)
    if not username_available(clean):
        return AuthResult(False, None, "That username is already taken.", "duplicate_username")

    user = User(username=clean, is_active=True)
    user.set_password(password)

    try:
        with transactional("registering a user"):
            db.session.add(user)
    except IntegrityError:
        # Somebody registered the same name between the check and the commit.
        return AuthResult(False, None, "That username is already taken.", "duplicate_username")
    except SQLAlchemyError:
        return AuthResult(
            False, None, "We could not create your account right now. Please try again.",
            "server_error",
        )

    logger.info("New account created: user_id=%s", user.id)
    return AuthResult(True, user, "Account created.", "created")


def authenticate_password(username: str | None, password: str | None) -> AuthResult:
    """Verify a username/password pair.

    The hash is always computed, even for an unknown username, so that the
    response time does not reveal whether the account exists.
    """
    user = find_by_username(username)

    if user is None:
        # Constant-ish work against a throwaway hash.
        _burn_cycles(password or "")
        return AuthResult(False, None, GENERIC_LOGIN_FAILURE, "invalid_credentials")

    if not password or not user.check_password(password):
        return AuthResult(False, None, GENERIC_LOGIN_FAILURE, "invalid_credentials")

    if not user.is_active:
        logger.warning("Sign-in refused for disabled account user_id=%s", user.id)
        return AuthResult(
            False, None, "This account has been disabled. Please contact an administrator.",
            "account_disabled",
        )

    return AuthResult(True, user, "Signed in.", "ok")


def process_password_login(username: str | None, password: str | None) -> AuthResult:
    """Domain-level login decision. The HTTP layer translates it into a response."""
    return authenticate_password(username, password)


def resolve_after_login_target(raw_target: str | None, *, fallback_url: str = "/dashboard") -> str:
    """Return a safe internal target for a post-login redirect."""
    from urllib.parse import urlparse

    from flask import has_request_context, url_for

    from utils.security import is_safe_redirect_target

    if not raw_target:
        return fallback_url

    if not has_request_context():
        parsed = urlparse(raw_target)
        if parsed.scheme in ("", "http", "https") and not parsed.netloc and not raw_target.startswith("//"):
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
        return AuthResult(False, None, "Your current password is incorrect.", "invalid_credentials")

    ok, message = validate_password(new_password, user.username)
    if not ok:
        return AuthResult(False, None, message, "invalid_input")

    ok, message = validate_password_confirmation(new_password, confirmation)
    if not ok:
        return AuthResult(False, None, message, "invalid_input")

    if user.check_password(new_password):
        return AuthResult(
            False, None, "Your new password must be different from the current one.",
            "invalid_input",
        )

    try:
        with transactional("changing a password"):
            user.set_password(new_password)
    except SQLAlchemyError:
        return AuthResult(
            False, None, "We could not change your password right now. Please try again.",
            "server_error",
        )

    logger.info("Password changed for user_id=%s", user.id)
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
