"""Creation, validation, activity tracking, and revocation of login sessions."""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app, session
from flask_login import login_user

from extensions import db
from models.session_record import SessionRecord
from models.user import User
from services.security_event_service import record_security_event
from utils.security import client_ip, client_user_agent

SESSION_TOKEN_KEY = "_facelogin_session_token"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _timeout(name: str) -> timedelta:
    """Return a positive configured timeout, even after a bad runtime override."""
    minutes = max(1, int(current_app.config[name]))
    return timedelta(minutes=minutes)


def _expiry_reason(record: SessionRecord, now: datetime) -> str | None:
    """Return the timeout that has expired, with absolute lifetime taking priority."""
    if now - _as_utc(record.created_at) >= _timeout("SESSION_ABSOLUTE_TIMEOUT_MINUTES"):
        return "absolute_timeout"
    if now - _as_utc(record.last_activity_at) >= _timeout(
        "SESSION_IDLE_TIMEOUT_MINUTES"
    ):
        return "idle_timeout"
    return None


def current_session_record() -> SessionRecord | None:
    """Return the record for this browser without exposing its raw token."""
    token = session.get(SESSION_TOKEN_KEY)
    if not isinstance(token, str) or not token:
        return None
    return SessionRecord.query.filter_by(token_hash=_token_hash(token)).first()


def _device_label(user_agent: str | None) -> str:
    """Reduce a raw user-agent to a non-identifying browser/OS label."""
    value = user_agent or ""
    if "Edg/" in value:
        browser = "Edge"
    elif "Firefox/" in value:
        browser = "Firefox"
    elif "Chrome/" in value or "CriOS/" in value:
        browser = "Chrome"
    elif "Safari/" in value:
        browser = "Safari"
    else:
        browser = "Browser"

    if "Windows" in value:
        platform = "Windows"
    elif "iPhone" in value:
        platform = "iPhone"
    elif "iPad" in value:
        platform = "iPad"
    elif "Android" in value:
        platform = "Android"
    elif "Macintosh" in value or "Mac OS" in value:
        platform = "macOS"
    elif "Linux" in value:
        platform = "Linux"
    else:
        platform = "unknown device"
    return f"{browser} on {platform}"


def _approximate_network(ip_address: str | None) -> str:
    """Mask host-specific IP bits before displaying network information."""
    if not ip_address:
        return "Network unavailable"
    try:
        address = ipaddress.ip_address(ip_address.split("%", 1)[0])
        if address.is_loopback:
            return "Local network"
        prefix = 24 if address.version == 4 else 64
        network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
        return f"{network.network_address}/{prefix}"
    except ValueError:
        return "Network unavailable"


def active_sessions_for_user(user: User) -> list[dict]:
    """Return active sessions with only coarse, user-useful metadata."""
    current = current_session_record()
    now = _utcnow()
    idle_cutoff = now - _timeout("SESSION_IDLE_TIMEOUT_MINUTES")
    absolute_cutoff = now - _timeout("SESSION_ABSOLUTE_TIMEOUT_MINUTES")
    records = (
        SessionRecord.query.filter_by(user_id=user.id, is_revoked=False)
        .filter(
            SessionRecord.last_activity_at > idle_cutoff,
            SessionRecord.created_at > absolute_cutoff,
        )
        .order_by(SessionRecord.last_activity_at.desc())
        .all()
    )
    return [
        {
            "id": record.id,
            "device": _device_label(record.user_agent),
            "network": _approximate_network(record.ip_address),
            "created_at": record.created_at.isoformat(),
            "last_activity_at": record.last_activity_at.isoformat(),
            "is_current": current is not None and record.id == current.id,
        }
        for record in records
    ]


def revoke_other_session(user: User, record_id: int) -> str:
    """Revoke an owned non-current session and return a stable result code."""
    record = SessionRecord.query.filter_by(id=record_id, user_id=user.id).first()
    if record is None or record.is_revoked:
        return "not_found"
    current = current_session_record()
    if current is not None and record.id == current.id:
        return "current_session"
    record.is_revoked = True
    record.revoked_at = _utcnow()
    record.revocation_reason = "revoked_by_user"
    db.session.commit()
    record_security_event(user, "session_revoked", details="revoked_by_user")
    return "revoked"


def revoke_all_other_sessions(user: User) -> int:
    """Revoke every active session for *user* except this browser."""
    current = current_session_record()
    now = _utcnow()
    idle_cutoff = now - _timeout("SESSION_IDLE_TIMEOUT_MINUTES")
    absolute_cutoff = now - _timeout("SESSION_ABSOLUTE_TIMEOUT_MINUTES")
    query = SessionRecord.query.filter_by(user_id=user.id, is_revoked=False).filter(
        SessionRecord.last_activity_at > idle_cutoff,
        SessionRecord.created_at > absolute_cutoff,
    )
    if current is not None:
        query = query.filter(SessionRecord.id != current.id)
    records = query.all()
    now = _utcnow()
    for record in records:
        record.is_revoked = True
        record.revoked_at = now
        record.revocation_reason = "revoked_by_user"
    if records:
        db.session.commit()
        record_security_event(user, "session_revoked", details="revoked_by_user")
    return len(records)


def create_session(user: User) -> SessionRecord:
    """Create a fresh database record and bind it to the Flask session."""
    previous = current_session_record()
    now = _utcnow()
    if previous is not None and not previous.is_revoked:
        previous.is_revoked = True
        previous.revoked_at = now
        previous.revocation_reason = "rotated"

    token = secrets.token_urlsafe(32)
    record = SessionRecord(
        user_id=user.id,
        token_hash=_token_hash(token),
        created_at=now,
        last_activity_at=now,
        ip_address=client_ip(),
        user_agent=client_user_agent(),
    )
    db.session.add(record)
    db.session.commit()
    session[SESSION_TOKEN_KEY] = token
    return record


def rotate_authenticated_session(
    user: User,
    reason: str = "authentication",
    *,
    revoke_others: bool = False,
) -> SessionRecord:
    """Replace all browser-side session state and its database identifier.

    Use this after authentication or any security/privilege state change. The
    old database record is revoked before a fresh random token is installed,
    and attacker-supplied pre-authentication keys are discarded wholesale.
    ``revoke_others`` additionally invalidates every other browser for security
    events such as a confirmed password change.
    """
    now = _utcnow()
    if revoke_others:
        previous_records = SessionRecord.query.filter_by(
            user_id=user.id, is_revoked=False
        ).all()
    else:
        previous = current_session_record()
        previous_records = [previous] if previous is not None else []

    for previous in previous_records:
        if not previous.is_revoked:
            previous.is_revoked = True
            previous.revoked_at = now
            previous.revocation_reason = reason[:80]

    token = secrets.token_urlsafe(32)
    record = SessionRecord(
        user_id=user.id,
        token_hash=_token_hash(token),
        created_at=now,
        last_activity_at=now,
        ip_address=client_ip(),
        user_agent=client_user_agent(),
    )
    db.session.add(record)
    db.session.commit()

    from services.i18n import clear_session_preserving_language

    clear_session_preserving_language()
    if not login_user(user, remember=False):  # defensive: callers already check this
        raise RuntimeError("Cannot establish a session for an inactive account.")
    session.permanent = True
    session[SESSION_TOKEN_KEY] = token
    return record


def validate_and_touch(user: User) -> bool:
    """Validate this login and periodically persist its latest activity.

    A login cookie created before this feature was deployed is upgraded to a
    database-backed session on its first authenticated request.
    """
    token = session.get(SESSION_TOKEN_KEY)
    if not isinstance(token, str) or not token:
        create_session(user)
        return True

    record = current_session_record()
    if record is None or record.user_id != user.id or record.is_revoked:
        return False

    now = _utcnow()
    expiry_reason = _expiry_reason(record, now)
    if expiry_reason is not None:
        record.is_revoked = True
        record.revoked_at = now
        record.revocation_reason = expiry_reason
        db.session.commit()
        record_security_event(user, "session_revoked", details=expiry_reason)
        return False

    configured_update_seconds = max(
        0, int(current_app.config["SESSION_ACTIVITY_UPDATE_SECONDS"])
    )
    # Persist activity often enough to stay safely inside even a very short
    # idle timeout, regardless of an overly large write-throttle setting.
    idle_half_life = max(
        1, int(_timeout("SESSION_IDLE_TIMEOUT_MINUTES").total_seconds() / 2)
    )
    update_seconds = min(configured_update_seconds, idle_half_life)
    elapsed = (now - _as_utc(record.last_activity_at)).total_seconds()
    if elapsed >= update_seconds:
        record.last_activity_at = now
        record.ip_address = client_ip()
        record.user_agent = client_user_agent()
        db.session.commit()
    return True


def revoke_current_session(reason: str = "logout") -> bool:
    """Revoke this browser's record. Returns whether a record was found."""
    record = current_session_record()
    if record is None:
        session.pop(SESSION_TOKEN_KEY, None)
        return False

    if not record.is_revoked:
        record.is_revoked = True
        record.revoked_at = _utcnow()
        record.revocation_reason = reason[:80]
        db.session.commit()
    session.pop(SESSION_TOKEN_KEY, None)
    return True
