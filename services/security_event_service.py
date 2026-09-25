"""Security-event auditing for sensitive account actions."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError

from extensions import db
from models.security_event import SecurityEvent
from models.user import User
from utils.security import client_ip, client_user_agent
from utils.transactions import transactional

logger = logging.getLogger(__name__)


def record_security_event(
    user: User | None,
    event_type: str,
    *,
    details: str | None = None,
    commit: bool = True,
) -> SecurityEvent | None:
    """Write a security audit entry. These events are intentionally coarse-grained."""
    entry = SecurityEvent(
        user_id=user.id if user is not None else None,
        event_type=event_type[:50],
        details=(details or None) and details[:255],
        created_at=datetime.now(timezone.utc),
        ip_address=client_ip(),
        user_agent=client_user_agent(),
    )
    try:
        with transactional("recording a security event") if commit else nullcontext():
            db.session.add(entry)
    except SQLAlchemyError:
        return None

    logger.info(
        "Security event recorded: type=%s user_id=%s details=%s",
        event_type,
        getattr(user, "id", None),
        details,
        extra={"event": "security.event", "audit_user_id": getattr(user, "id", None)},
    )
    return entry
