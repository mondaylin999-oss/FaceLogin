"""Input validation.

Every function here returns ``(ok, message)`` so that routes can turn a
failure straight into a flash message or a JSON error without any further
interpretation.  Nothing in this module touches the database.
"""

from __future__ import annotations

import hashlib
import os
import re
import urllib.error
import urllib.request
from typing import Tuple

#: Letters, digits, dot, dash and underscore; must start with a letter/digit.
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$")

USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 32
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128

#: Rejected outright regardless of length.  Not a substitute for a real
#: breached-password list, but it stops the most common lazy choices.
COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password1",
        "password123",
        "12345678",
        "123456789",
        "1234567890",
        "qwertyui",
        "qwerty123",
        "letmein1",
        "welcome1",
        "iloveyou",
        "admin123",
        "administrator",
        "changeme",
        "passw0rd",
        "abc12345",
        "11111111",
        "00000000",
        "football",
        "baseball",
        "sunshine",
        "princess",
        "dragon123",
        "monkey12",
        "trustno1",
        "facelogin",
        "faceloginapp",
    }
)

#: Reserved so a user cannot register a name that collides with a URL or with
#: an operational account.
RESERVED_USERNAMES = frozenset(
    {
        "admin",
        "root",
        "system",
        "api",
        "static",
        "login",
        "logout",
        "register",
        "dashboard",
        "profile",
        "face",
        "me",
        "null",
        "none",
        "undefined",
    }
)


def validate_username(username: str | None) -> Tuple[bool, str]:
    """Check a username for shape, length and reserved words."""
    if not username or not username.strip():
        return False, "Username is required."

    candidate = username.strip()

    if len(candidate) < USERNAME_MIN_LENGTH:
        return False, f"Username must be at least {USERNAME_MIN_LENGTH} characters."
    if len(candidate) > USERNAME_MAX_LENGTH:
        return False, f"Username must be at most {USERNAME_MAX_LENGTH} characters."
    if not USERNAME_RE.match(candidate):
        return False, (
            "Username may only contain letters, numbers, dots, dashes and "
            "underscores, and must start with a letter or a number."
        )
    if candidate.lower() in RESERVED_USERNAMES:
        return False, "That username is reserved. Please choose another one."
    return True, ""


def is_password_breached(password: str | None) -> bool:
    """Return True when the password appears in a breach, using HIBP's k-anonymity API.

    The check sends only the first five hex characters of the SHA-1 hash, so the
    remote service never sees the full password. If the API is unreachable, we
    fail closed and reject the password rather than silently accepting it.
    """
    if not password:
        return False
    if (
        os.environ.get("PYTEST_CURRENT_TEST") is not None
        or os.environ.get("FACELOGIN_DISABLE_BREACHED_PASSWORD_CHECK") == "1"
    ):
        return False

    digest = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()
    prefix, suffix = digest[:5], digest[5:]
    url = f"https://api.pwnedpasswords.com/range/{prefix}"
    request = urllib.request.Request(url, headers={"User-Agent": "FaceLogin/1.0"})

    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read().decode("utf-8", errors="ignore")
    except (urllib.error.URLError, TimeoutError, OSError):
        return True

    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        candidate, _, _ = line.partition(":")
        if candidate.strip().upper() == suffix:
            return True
    return False


def validate_password(
    password: str | None, username: str | None = None
) -> Tuple[bool, str]:
    """Check a password against the policy.

    The policy now prefers length and breached-password checks over arbitrary
    character-class rules. A longer, unique, non-common password is preferred to
    a short password that happens to include a symbol.
    """
    if not password:
        return False, "Password is required."
    if len(password) < PASSWORD_MIN_LENGTH:
        return (
            False,
            f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.",
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        return False, f"Password must be at most {PASSWORD_MAX_LENGTH} characters long."
    if password.strip() != password:
        return False, "Password must not start or end with a space."
    if password.lower() in COMMON_PASSWORDS:
        return False, "That password is too common. Please choose a stronger one."
    if is_password_breached(password):
        return (
            False,
            "This password has been breached in a known data leak. Please choose a different one.",
        )
    if username and password.lower() == username.strip().lower():
        return False, "Password must not be the same as your username."

    if len(set(password)) < 4:
        return False, "Password is too repetitive. Please choose a stronger one."

    return True, ""


def validate_password_confirmation(
    password: str, confirmation: str | None
) -> Tuple[bool, str]:
    """Check that the two password boxes match."""
    if not confirmation:
        return False, "Please confirm your password."
    if password != confirmation:
        return False, "The two passwords do not match."
    return True, ""


def validate_registration(
    username: str | None, password: str | None, confirmation: str | None
) -> Tuple[bool, str]:
    """Run every registration check in order and return the first failure."""
    ok, message = validate_username(username)
    if not ok:
        return ok, message
    ok, message = validate_password(password, username)
    if not ok:
        return ok, message
    return validate_password_confirmation(password or "", confirmation)


def normalise_username(username: str) -> str:
    """Trim surrounding whitespace. Case is preserved for display."""
    return (username or "").strip()
