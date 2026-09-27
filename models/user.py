"""The :class:`User` model -- one row per account."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TypedDict
from sqlalchemy.orm import Mapped

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db


def _utcnow() -> datetime:
    """Timezone-aware UTC now (``datetime.utcnow`` is deprecated in 3.12)."""
    return datetime.now(timezone.utc)


class PublicUserPayload(TypedDict):
    id: int
    username: str
    created_at: str | None
    is_active: bool
    face_registered: bool
    face_samples: int
    passkey_count: int


class User(UserMixin, db.Model):
    """A FaceLogin account.

    A user always has a password (the fallback authentication factor) and
    optionally has one or more face embeddings (:class:`~models.face_data.FaceData`).

    The password is never stored -- only a salted PBKDF2 hash produced by
    Werkzeug.  Nothing in this class ever returns or logs the hash.
    """

    __tablename__ = "users"

    id: Mapped[int] = db.Column(db.Integer, primary_key=True)
    username: Mapped[str] = db.Column(
        db.String(64), unique=True, nullable=False, index=True
    )
    password_hash: Mapped[str] = db.Column(db.String(255), nullable=False)
    created_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
    # Column, not the UserMixin property: a disabled account can never sign in
    # by face or by password, but its history is preserved.
    is_active: Mapped[bool] = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.text("true")
    )
    failed_login_attempts: Mapped[int] = db.Column(
        db.Integer, nullable=False, default=0, server_default=db.text("0")
    )
    locked_until: Mapped[datetime | None] = db.Column(
        db.DateTime(timezone=True), nullable=True
    )
    # Stable opaque WebAuthn user handle. It is created on first passkey setup
    # and contains no username or other identifying information.
    webauthn_user_handle: Mapped[bytes | None] = db.Column(
        db.LargeBinary(64), nullable=True, unique=True
    )

    # -- Relationships -----------------------------------------------------
    # Deleting a user removes their biometric data and their history with them.
    faces = db.relationship(
        "FaceData",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )
    login_logs = db.relationship(
        "LoginLog",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="dynamic",
        order_by="LoginLog.login_time.desc()",
    )
    passkeys = db.relationship(
        "PasskeyCredential",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )
    security_events = db.relationship(
        "SecurityEvent",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="dynamic",
        order_by="SecurityEvent.created_at.desc()",
    )
    session_records = db.relationship(
        "SessionRecord",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="dynamic",
        order_by="SessionRecord.created_at.desc()",
    )

    __table_args__ = (
        db.Index("ix_users_username_lower", db.func.lower(username), unique=True),
    )

    # -- Password handling -------------------------------------------------
    def set_password(self, password: str) -> None:
        """Hash *password* with PBKDF2-SHA256 and store the hash."""
        self.password_hash = generate_password_hash(
            password, method="pbkdf2:sha256:600000"
        )

    def check_password(self, password: str) -> bool:
        """Return True when *password* matches the stored hash."""
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    # -- Convenience -------------------------------------------------------
    @property
    def has_face(self) -> bool:
        """True when the account has at least one active face embedding."""
        return any(face.is_active for face in self.faces)

    @property
    def active_face_count(self) -> int:
        """How many usable face samples are enrolled."""
        return sum(1 for face in self.faces if face.is_active)

    @property
    def login_count(self) -> int:
        """Number of successful logins recorded for this user."""
        from models.login_log import LoginLog  # local import: avoids a cycle

        return self.login_logs.filter(LoginLog.success.is_(True)).count()

    def get_id(self) -> str:  # Flask-Login
        return str(self.id)

    def to_public_dict(self) -> PublicUserPayload:
        """A JSON-safe view of the account.

        Deliberately contains no password hash and no biometric data -- this is
        the only shape of user data that is ever allowed to reach the browser.
        """
        return {
            "id": self.id,
            "username": self.username,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "is_active": self.is_active,
            "face_registered": self.has_face,
            "face_samples": self.active_face_count,
            "passkey_count": len(self.passkeys),
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User {self.id} {self.username!r}>"
