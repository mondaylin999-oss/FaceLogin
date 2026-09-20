"""Database-backed records for active browser sessions."""

from __future__ import annotations

from datetime import datetime, timezone

from extensions import db


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SessionRecord(db.Model):
    """A revocable server-side record linked to a signed Flask session.

    The browser's opaque token is never stored here. Only its SHA-256 hash is
    persisted, so a database read cannot be used to impersonate a user.
    """

    __tablename__ = "session_records"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    last_activity_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )
    ip_address = db.Column(db.String(64), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)
    is_revoked = db.Column(
        db.Boolean, nullable=False, default=False, server_default=db.text("false"), index=True
    )
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revocation_reason = db.Column(db.String(80), nullable=True)

    user = db.relationship("User", back_populates="session_records")

    __table_args__ = (
        db.Index("ix_session_records_user_active", "user_id", "is_revoked"),
    )

    def to_safe_dict(self) -> dict:
        """Return metadata suitable for an account-security screen."""
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_activity_at": (
                self.last_activity_at.isoformat() if self.last_activity_at else None
            ),
            "ip_address": self.ip_address,
            "user_agent": self.user_agent,
            "is_revoked": self.is_revoked,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
            "revocation_reason": self.revocation_reason,
        }
