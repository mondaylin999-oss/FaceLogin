"""
The embedding search layer.

Everything that needs "who does this face belong to?" goes through
:class:`EmbeddingIndex`.  Only this file knows *how* the search happens, which
is what makes the storage strategy replaceable.

The shipped implementation, :class:`InMemoryEmbeddingIndex`, keeps every active
embedding in one ``(N, 512)`` float32 matrix and answers a query with a single
matrix-vector product.  With L2-normalised rows that product *is* the cosine
similarity, so a lookup over a few thousand samples costs well under a
millisecond and never touches the disk.

Freshness is checked with one cheap aggregate query per search
(``SELECT COUNT(*), MAX(updated_at) FROM face_data WHERE is_active``).  That is
deliberate: it keeps several Gunicorn/Waitress workers consistent with each
other, which a purely in-process cache cannot do.

Replacing it with pgvector
--------------------------
Install the extension, change ``face_data.face_encoding`` to ``vector(512)``,
and write a ``PgVectorEmbeddingIndex`` whose :meth:`search` runs::

    SELECT user_id, id, embedding <=> :probe AS distance
    FROM face_data WHERE is_active ORDER BY distance LIMIT :k

``<=>`` is pgvector's cosine-distance operator, so the numbers mean exactly the
same thing and no threshold has to be retuned.  Point :func:`get_index` at the
new class; nothing else in the application changes.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Iterable, Protocol

import numpy as np

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Candidate:
    """One search hit."""

    user_id: int
    face_id: int
    distance: float

    @property
    def similarity(self) -> float:
        """Cosine similarity, for display (1.0 = identical)."""
        return 1.0 - self.distance


@dataclass(frozen=True)
class MatchResult:
    """The outcome of an identification attempt."""

    matched: bool
    user_id: int | None
    distance: float | None
    #: Distance of the best candidate belonging to a *different* user.
    runner_up_distance: float | None
    #: ``matched`` / ``no_match`` / ``ambiguous`` / ``no_enrolled_faces``
    reason: str

    @property
    def confidence(self) -> float | None:
        """A 0..1 score for logging and for the dashboard. Never sent raw."""
        if self.distance is None:
            return None
        return max(0.0, min(1.0, 1.0 - self.distance))


class EmbeddingIndex(Protocol):
    """The contract every search backend must satisfy."""

    def search(self, probe: np.ndarray, top_k: int = 5) -> list[Candidate]:
        """Return the *top_k* nearest enrolled samples, nearest first."""
        ...

    def invalidate(self) -> None:
        """Forget any cached state (called after enrolment or deletion)."""
        ...


class InMemoryEmbeddingIndex:
    """Brute-force cosine search over a cached matrix of active embeddings."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._matrix: np.ndarray | None = None       # (N, D) float32, rows unit-length
        self._user_ids: np.ndarray | None = None     # (N,) int64
        self._face_ids: np.ndarray | None = None     # (N,) int64
        self._stamp: tuple[int, str] | None = None   # (row count, max updated_at)

    # -- Public API --------------------------------------------------------
    def search(self, probe: np.ndarray, top_k: int = 5) -> list[Candidate]:
        """Nearest enrolled samples to *probe*, by cosine distance."""
        vector = np.asarray(probe, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(vector))
        if norm < 1e-8:
            raise ValueError("Cannot search with a zero-length embedding.")
        vector = vector / norm

        matrix, user_ids, face_ids = self._ensure_loaded()
        if matrix is None or matrix.shape[0] == 0:
            return []
        if matrix.shape[1] != vector.shape[0]:
            # A model change (e.g. buffalo_l -> buffalo_s) invalidates old rows.
            logger.error(
                "Embedding dimension mismatch: stored=%d probe=%d. "
                "Users enrolled with the previous model must re-register.",
                matrix.shape[1], vector.shape[0],
            )
            return []

        similarities = matrix @ vector           # (N,) because rows are unit-length
        distances = 1.0 - similarities
        k = int(min(max(top_k, 1), distances.shape[0]))
        # argpartition is O(N); a full sort of every sample would be wasteful.
        nearest = np.argpartition(distances, k - 1)[:k]
        nearest = nearest[np.argsort(distances[nearest])]

        return [
            Candidate(
                user_id=int(user_ids[i]),
                face_id=int(face_ids[i]),
                distance=float(distances[i]),
            )
            for i in nearest
        ]

    def invalidate(self) -> None:
        """Drop the cache so the next search reloads from the database."""
        with self._lock:
            self._matrix = None
            self._user_ids = None
            self._face_ids = None
            self._stamp = None

    def warm(self) -> int:
        """Load the matrix now and return how many samples it holds."""
        self._ensure_loaded()
        return self.size

    @property
    def size(self) -> int:
        """How many samples are currently cached."""
        return 0 if self._matrix is None else int(self._matrix.shape[0])

    # -- Internals ---------------------------------------------------------
    def _ensure_loaded(self):
        """Reload the matrix if the database changed since it was built."""
        stamp = self._database_stamp()
        with self._lock:
            if self._matrix is not None and self._stamp == stamp:
                return self._matrix, self._user_ids, self._face_ids
            self._rebuild_locked()
            self._stamp = stamp
            return self._matrix, self._user_ids, self._face_ids

    @staticmethod
    def _database_stamp() -> tuple[int, str]:
        """A cheap fingerprint of the active face_data rows."""
        from sqlalchemy import func, select

        from extensions import db
        from models.face_data import FaceData

        row = db.session.execute(
            select(func.count(FaceData.id), func.max(FaceData.updated_at)).where(
                FaceData.is_active.is_(True)
            )
        ).one()
        count = int(row[0] or 0)
        newest = row[1]
        return count, newest.isoformat() if newest else ""

    def _rebuild_locked(self) -> None:
        """Load every active embedding into memory. Caller holds the lock."""
        from models.face_data import FaceData

        rows: Iterable[FaceData] = (
            FaceData.query.filter(FaceData.is_active.is_(True))
            .order_by(FaceData.id.asc())
            .all()
        )

        vectors: list[np.ndarray] = []
        users: list[int] = []
        faces: list[int] = []
        for row in rows:
            try:
                vector = row.get_embedding()
            except ValueError:
                # One corrupt row must not break authentication for everyone.
                logger.warning("Skipping unreadable embedding face_data#%s", row.id)
                continue
            norm = float(np.linalg.norm(vector))
            if norm < 1e-8:
                logger.warning("Skipping zero-length embedding face_data#%s", row.id)
                continue
            vectors.append(vector / norm)
            users.append(int(row.user_id))
            faces.append(int(row.id))

        if not vectors:
            self._matrix = np.zeros((0, 0), dtype=np.float32)
            self._user_ids = np.zeros((0,), dtype=np.int64)
            self._face_ids = np.zeros((0,), dtype=np.int64)
            return

        width = max(v.shape[0] for v in vectors)
        keep = [i for i, v in enumerate(vectors) if v.shape[0] == width]
        if len(keep) != len(vectors):
            logger.warning(
                "Ignoring %d embedding(s) whose dimension differs from the majority (%d).",
                len(vectors) - len(keep), width,
            )
        self._matrix = np.vstack([vectors[i] for i in keep]).astype(np.float32)
        self._user_ids = np.asarray([users[i] for i in keep], dtype=np.int64)
        self._face_ids = np.asarray([faces[i] for i in keep], dtype=np.int64)
        logger.info("Face index rebuilt: %d sample(s), %d dimension(s).", len(keep), width)


# ---------------------------------------------------------------------- #
# Singleton                                                              #
# ---------------------------------------------------------------------- #
_index: InMemoryEmbeddingIndex | None = None
_index_lock = threading.Lock()


def get_index() -> InMemoryEmbeddingIndex:
    """Return the process-wide embedding index."""
    global _index
    if _index is None:
        with _index_lock:
            if _index is None:
                _index = InMemoryEmbeddingIndex()
    return _index


def reset_index() -> None:
    """Drop the index entirely. Used by the test-suite and by ``flask face-reindex``."""
    global _index
    with _index_lock:
        _index = None
