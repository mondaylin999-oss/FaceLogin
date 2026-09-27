"""The :class:`FaceData` model -- one row per enrolled face sample.

Storage format
--------------
The face embedding produced by InsightFace is a 512-dimension ``float32``
vector.  It is stored as a JSON array of floats in a ``TEXT`` column
(``face_encoding``), because:

* it is portable -- the same code runs on PostgreSQL, SQLite (tests) and
  anything else SQLAlchemy supports;
* it matches the column that already exists in the developer's ``face_login``
  database, so no destructive migration is needed;
* ``json.loads`` is safe, unlike ``eval`` / ``pickle``, which must never be
  used on data coming out of a database.

512 floats serialise to roughly 6-9 KB of JSON per sample.  With five samples
per user that is about 40 KB per account -- irrelevant for a portfolio-scale
deployment.

If you later outgrow a linear scan, switch the column to ``vector(512)`` from
the `pgvector <https://github.com/pgvector/pgvector>`_ extension.  The rest of
the application does not care: everything goes through
:class:`services.face_index.EmbeddingIndex`, and only that class has to change.
See services/face_index.py for the current search implementation.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Sequence

import numpy as np

from extensions import db


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FaceData(db.Model):
    """A single enrolled face sample belonging to a :class:`~models.user.User`."""

    __tablename__ = "face_data"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # The Python attribute is `face_embedding` (clearer), the SQL column keeps
    # its original name `face_encoding` so the pre-existing PostgreSQL table
    # keeps working untouched.
    face_embedding = db.Column("face_encoding", db.Text, nullable=False)

    #: 512 for buffalo_l.  Stored so a future model change is detectable.
    embedding_dim = db.Column(db.Integer, nullable=False, default=512)
    #: Which InsightFace pack produced this vector.
    model_name = db.Column(db.String(64), nullable=False, default="buffalo_l")
    #: The detector's confidence for the frame this vector came from.
    det_score = db.Column(db.Float, nullable=True)
    #: 0..MAX_FACE_SAMPLES-1 -- which capture in the enrolment run this was.
    sample_index = db.Column(db.Integer, nullable=False, default=0)
    #: Soft delete: re-registration deactivates the old vectors first, and only
    #: hard-deletes them once the new set is safely committed.
    is_active = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.text("true")
    )
    #: Relative path under UPLOAD_FOLDER, only when STORE_FACE_IMAGES is on.
    image_path = db.Column(db.String(255), nullable=True)

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    user = db.relationship("User", back_populates="faces")

    __table_args__ = (db.Index("ix_face_data_user_active", "user_id", "is_active"),)

    # -- Serialisation -----------------------------------------------------
    def set_embedding(self, vector: Sequence[float] | np.ndarray) -> None:
        """Store *vector* as JSON.

        The vector is expected to be L2-normalised already (see
        :func:`services.face_service.FaceService.embed`); normalising here as
        well would be wasted work, so we only validate the shape.
        """
        array = np.asarray(vector, dtype=np.float32).ravel()
        if array.size == 0:
            raise ValueError("Refusing to store an empty face embedding.")
        if not np.all(np.isfinite(array)):
            raise ValueError("Face embedding contains NaN or infinity.")
        self.embedding_dim = int(array.size)
        # round() keeps the JSON compact without measurably hurting accuracy:
        # cosine similarity changes by <1e-6 at six decimal places.
        self.face_embedding = json.dumps([round(float(x), 6) for x in array])

    def get_embedding(self) -> np.ndarray:
        """Return the stored vector as a ``float32`` NumPy array.

        Uses ``json.loads`` -- never ``eval`` -- and raises ``ValueError`` on
        anything that is not a flat list of numbers.
        """
        try:
            raw = json.loads(self.face_embedding)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"face_data#{self.id}: embedding is not valid JSON"
            ) from exc
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"face_data#{self.id}: embedding is not a non-empty list")
        try:
            array = np.asarray(raw, dtype=np.float32).ravel()
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"face_data#{self.id}: embedding contains non-numbers"
            ) from exc
        return array

    def to_safe_dict(self) -> dict:
        """Metadata about the sample -- **never** the vector itself.

        The embedding is biometric data; it does not leave the server.
        """
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "model": self.model_name,
            "dimensions": self.embedding_dim,
            "quality": round(self.det_score, 3) if self.det_score is not None else None,
            "is_active": self.is_active,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<FaceData {self.id} user={self.user_id} dim={self.embedding_dim}>"
