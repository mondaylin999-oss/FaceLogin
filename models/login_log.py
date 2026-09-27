"""The :class:`LoginLog` model -- the audit trail."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TypedDict
from sqlalchemy.orm import Mapped

from extensions import db


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LoginLogPayload(TypedDict):
    id: int
    login_time: str | None
    method: str
    success: bool
    ip_address: str | None


class LoginMethod:
    """Allowed values for :attr:`LoginLog.login_method`."""

    FACE = "face"
    PASSWORD = "password"
    PASSKEY = "passkey"

    ALL = (FACE, PASSWORD, PASSKEY)


class LoginLog(db.Model):
    """One row per authentication event.

    Successful events are always recorded.  Failed events are recorded too
    (``success = False``) so that a brute-force attempt is visible, but a
    failed attempt that cannot be attributed to a real account is stored with
    ``user_id = NULL`` rather than guessing.

    Nothing sensitive is written here: no password, no password hash, no face
    embedding, no face image.
    """

    __tablename__ = "login_logs"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    user_id: Mapped[int | None] = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,  # NULL = a failed attempt for an unknown identity
        index=True,
    )
    login_time: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )
    login_method: Mapped[str] = db.Column(db.String(20), nullable=False)
    success: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.text("true")
    )
    #: Supports IPv6 (45 chars) plus room for a port.
    ip_address: Mapped[str | None] = db.Column(db.String(64), nullable=True)
    user_agent: Mapped[str | None] = db.Column(db.String(255), nullable=True)
    #: A short, non-sensitive reason for a failure, e.g. "no_match".
    detail: Mapped[str | None] = db.Column(db.String(120), nullable=True)

    user = db.relationship("User", back_populates="login_logs")

    __table_args__ = (
        db.Index("ix_login_logs_user_time", "user_id", "login_time"),
        db.CheckConstraint(
            "login_method IN ('face', 'password', 'passkey')",
            name="ck_login_logs_method",
        ),
    )

    def to_dict(self) -> LoginLogPayload:
        """JSON-safe view used by the login-history page."""
        return {
            "id": self.id,
            "login_time": self.login_time.isoformat() if self.login_time else None,
            "method": self.login_method,
            "success": self.success,
            "ip_address": self.ip_address,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        status = "ok" if self.success else "fail"
        return f"<LoginLog {self.id} user={self.user_id} {self.login_method} {status}>"
