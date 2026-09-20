"""Creation, validation, activity tracking, and revocation of login sessions."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from flask import current_app, session

from extensions import db
from models.session_record import SessionRecord
from models.user import User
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


def current_session_record() -> SessionRecord | None:
    """Return the record for this browser without exposing its raw token."""
    token = session.get(SESSION_TOKEN_KEY)
    if not isinstance(token, str) or not token:
        return None
    return SessionRecord.query.filter_by(token_hash=_token_hash(token)).first()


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
    update_seconds = max(0, int(current_app.config["SESSION_ACTIVITY_UPDATE_SECONDS"]))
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
