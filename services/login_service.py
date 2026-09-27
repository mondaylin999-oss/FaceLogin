"""
The audit trail: recording authentication events and reading them back.

Rules enforced here
-------------------
* A successful login **always** produces a row.
* No password, hash, embedding or image is ever written to a log row.
* A user can only ever read their own history (the queries are keyed by
  ``user.id``, never by a value taken from the request).
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import TypedDict, cast
from flask_sqlalchemy.pagination import Pagination
from flask_sqlalchemy.query import Query as FlaskQuery
from sqlalchemy.orm import Query

from sqlalchemy.exc import SQLAlchemyError

from extensions import db
from models.login_log import LoginLog, LoginMethod
from models.user import User
from utils.security import client_ip, client_user_agent
from utils.transactions import transactional

logger = logging.getLogger(__name__)


class LoginStatistics(TypedDict):
    total: int
    face: int
    password: int
    passkey: int
    last_30_days: int
    failed_last_7_days: int


def _history_query(user: User) -> Query[LoginLog]:
    """Typed persistence boundary over Flask-SQLAlchemy's dynamic query handle."""
    return cast(Query[LoginLog], LoginLog.query.filter(LoginLog.user_id == user.id))


def record_login(
    user: User | None,
    method: str,
    *,
    success: bool = True,
    detail: str | None = None,
    commit: bool = True,
) -> LoginLog | None:
    """Write one authentication event.

    A failure to write the audit row must never block a legitimate sign-in, so
    database errors are logged and swallowed -- the function returns ``None``.
    """
    if method not in LoginMethod.ALL:
        raise ValueError(f"Unknown login method {method!r}")

    from services.metrics import record_login_outcome

    record_login_outcome(method, success)

    entry = LoginLog(
        user_id=user.id if user is not None else None,
        login_method=method,
        success=success,
        login_time=datetime.now(timezone.utc),
        ip_address=client_ip(),
        user_agent=client_user_agent(),
        detail=(detail or None) and detail[:120],
    )
    try:
        with (
            transactional(
                "recording a login event",
            )
            if commit
            else nullcontext()
        ):
            db.session.add(entry)
    except SQLAlchemyError:
        return None

    logger.info(
        "Authentication %s: user_id=%s method=%s%s",
        "succeeded" if success else "failed",
        getattr(user, "id", None),
        method,
        f" ({detail})" if detail else "",
        extra={
            "event": "authentication.attempt",
            "audit_user_id": getattr(user, "id", None),
        },
    )
    return entry


def history_page(user: User, page: int = 1, per_page: int = 20) -> Pagination:
    """A paginated slice of *user*'s own history, newest first."""
    page = max(1, int(page or 1))
    per_page = max(1, min(int(per_page or 20), 100))
    return cast(
        FlaskQuery,
        _history_query(user).order_by(LoginLog.login_time.desc(), LoginLog.id.desc()),
    ).paginate(page=page, per_page=per_page, error_out=False)


def recent_logins(user: User, limit: int = 5) -> list[LoginLog]:
    """The *limit* most recent successful logins for *user*."""
    return (
        _history_query(user)
        .filter(LoginLog.success.is_(True))
        .order_by(LoginLog.login_time.desc(), LoginLog.id.desc())
        .limit(max(1, int(limit)))
        .all()
    )


def last_login_before_current(user: User) -> LoginLog | None:
    """The login before the one happening right now, for "Last login: ...".

    The current sign-in has already been recorded by the time the dashboard
    renders, so the second-most-recent row is the one the user means.
    """
    rows = (
        _history_query(user)
        .filter(LoginLog.success.is_(True))
        .order_by(LoginLog.login_time.desc(), LoginLog.id.desc())
        .limit(2)
        .all()
    )
    return rows[1] if len(rows) > 1 else None


def login_statistics(user: User) -> LoginStatistics:
    """Counts shown on the dashboard cards."""
    base = _history_query(user).filter(LoginLog.success.is_(True))
    total = base.count()
    by_face = base.filter(LoginLog.login_method == LoginMethod.FACE).count()
    by_password = base.filter(LoginLog.login_method == LoginMethod.PASSWORD).count()
    by_passkey = base.filter(LoginLog.login_method == LoginMethod.PASSKEY).count()
    since = datetime.now(timezone.utc) - timedelta(days=30)
    return {
        "total": total,
        "face": by_face,
        "password": by_password,
        "passkey": by_passkey,
        "last_30_days": base.filter(LoginLog.login_time >= since).count(),
        "failed_last_7_days": _history_query(user)
        .filter(
            LoginLog.success.is_(False),
            LoginLog.login_time >= datetime.now(timezone.utc) - timedelta(days=7),
        )
        .count(),
    }
