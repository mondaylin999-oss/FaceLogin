"""WebAuthn credential records used for passkey authentication."""

from __future__ import annotations

from datetime import datetime, timezone

from extensions import db


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PasskeyCredential(db.Model):
    """A public-key credential; private key material never leaves the authenticator."""

    __tablename__ = "passkey_credentials"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credential_id = db.Column(db.LargeBinary, nullable=False, unique=True)
    public_key = db.Column(db.LargeBinary, nullable=False)
    sign_count = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    rp_id = db.Column(db.String(255), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False, default="Passkey")
    transports = db.Column(db.String(255), nullable=True)
    device_type = db.Column(db.String(32), nullable=True)
    backed_up = db.Column(
        db.Boolean, nullable=False, default=False, server_default=db.text("false")
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    last_used_at = db.Column(db.DateTime(timezone=True), nullable=True)

    user = db.relationship("User", back_populates="passkeys")

    __table_args__ = (db.Index("ix_passkey_credentials_user_rp", "user_id", "rp_id"),)

    def to_safe_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "rp_id": self.rp_id,
            "device_type": self.device_type,
            "backed_up": self.backed_up,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_used_at": (
                self.last_used_at.isoformat() if self.last_used_at else None
            ),
        }
