"""
Basic liveness (challenge-response) for face login.

How it works
------------
When a face login starts, the server picks N random actions from
:data:`CHALLENGES` and hands the browser an opaque ``challenge_id``.  The
browser streams frames; for each frame the server measures head pose and
decides whether the *current* action has been performed.  Only after every
action has been observed -- and only if every frame belonged to the same
person -- is the identification result accepted.

Why the state lives on the server
---------------------------------
Face embeddings are biometric data and must never reach the browser
(requirement 50), so they cannot be kept in Flask's signed-cookie session.
:class:`ChallengeStore` therefore keeps them in process memory, keyed by a
random 128-bit token, with a hard expiry.  The cookie only ever carries the
token.

.. warning::
   Because the store is per-process, a multi-worker deployment needs sticky
   sessions (``ip_hash`` in nginx) or a shared backend. See deploy/README.md.

.. warning::
   **This is not full anti-spoofing.**  A head-turn challenge defeats a
   printed photograph and a still image on a phone, and it makes a casual
   replay attack harder.  It does not defeat a prepared video, a 3D mask, or a
   deepfake.  Do not deploy FaceLogin as a high-security biometric system
   without a dedicated presentation-attack-detection model.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Protocol

import numpy as np

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LivenessEvaluation:
    """Typed outcome of evaluating a single frame against a liveness challenge."""

    passed: bool
    message: str

    def to_dict(self) -> dict[str, bool | str]:
        return {"passed": self.passed, "message": self.message}


# ---------------------------------------------------------------------- #
# The challenges                                                         #
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class Challenge:
    """One action the user is asked to perform."""

    key: str
    instruction: str
    #: Short hint shown under the video.
    hint: str


CHALLENGES: tuple[Challenge, ...] = (
    Challenge(
        "center", "Look straight at the camera.", "Keep your head level and still."
    ),
    Challenge(
        "left", "Slowly turn your head to your LEFT.", "Keep your eyes on the screen."
    ),
    Challenge(
        "right", "Slowly turn your head to your RIGHT.", "Keep your eyes on the screen."
    ),
)

_BY_KEY = {c.key: c for c in CHALLENGES}


class ShuffleRandom(Protocol):
    """The only random-generator operation needed for challenge ordering."""

    def shuffle(self, values: list[str]) -> None: ...


def _wall_clock() -> float:
    return time.time()


def build_sequence(count: int, rng: ShuffleRandom | None = None) -> list[str]:
    """Pick *count* challenges at random, always ending on ``center``.

    Ending on ``center`` means the frame used for the final identity decision
    is a clean frontal shot, which is what the recognition model is best at.
    The turn challenges are shuffled so the order cannot be pre-recorded.
    """
    random = secrets.SystemRandom() if rng is None else rng
    turns = ["left", "right"]
    random.shuffle(turns)
    sequence = [turns[i % len(turns)] for i in range(max(0, count - 1))]
    sequence.append("center")
    return sequence


def evaluate(challenge_key: str, yaw: float, config) -> tuple[bool, str]:
    """Has *yaw* (degrees) satisfied *challenge_key*?

    Returns ``(passed, message)``.  Positive yaw means the subject turned
    towards their own left -- see ``FaceService._measure_yaw``.
    """
    turn_threshold = float(config.get("LIVENESS_YAW_THRESHOLD", 16.0))
    center_max = float(config.get("LIVENESS_CENTER_YAW_MAX", 10.0))

    if challenge_key == "center":
        if abs(yaw) <= center_max:
            return True, "Good."
        return False, "Please face the camera directly."
    if challenge_key == "left":
        if yaw >= turn_threshold:
            return True, "Good."
        return False, "Turn a little further to your left."
    if challenge_key == "right":
        if yaw <= -turn_threshold:
            return True, "Good."
        return False, "Turn a little further to your right."
    raise ValueError(f"Unknown liveness challenge {challenge_key!r}")


# ---------------------------------------------------------------------- #
# Server-side session state                                              #
# ---------------------------------------------------------------------- #
@dataclass
class ChallengeSession:
    """The state of one in-flight face-login attempt."""

    challenge_id: str
    sequence: list[str]
    expires_at: float
    #: Index into :attr:`sequence` of the action currently being asked for.
    step: int = 0
    #: Frames submitted so far (passed or not) -- caps grinding.
    attempts: int = 0
    #: Embeddings of the frames that passed, newest last. Server-side only.
    embeddings: list[np.ndarray] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    _clock: Callable[[], float] = field(default=_wall_clock, repr=False, compare=False)

    @property
    def current_key(self) -> str:
        return self.sequence[min(self.step, len(self.sequence) - 1)]

    @property
    def current_challenge(self) -> Challenge:
        return _BY_KEY[self.current_key]

    @property
    def complete(self) -> bool:
        return self.step >= len(self.sequence)

    @property
    def expired(self) -> bool:
        return self._clock() > self.expires_at

    def public_state(self) -> dict:
        """What the browser is allowed to know. No embeddings, ever."""
        if self.complete:
            return {
                "challenge_id": self.challenge_id,
                "step": self.step,
                "total": len(self.sequence),
                "complete": True,
            }
        challenge = self.current_challenge
        return {
            "challenge_id": self.challenge_id,
            "step": self.step,
            "total": len(self.sequence),
            "complete": False,
            "action": challenge.key,
            "instruction": challenge.instruction,
            "hint": challenge.hint,
            "seconds_left": max(0, int(self.expires_at - self._clock())),
        }


class ChallengeStore:
    """A small, thread-safe, self-expiring dictionary of live attempts."""

    def __init__(
        self,
        max_sessions: int = 500,
        *,
        clock: Callable[[], float] | None = None,
        rng: ShuffleRandom | None = None,
    ) -> None:
        self._sessions: dict[str, ChallengeSession] = {}
        self._lock = threading.Lock()
        self._max_sessions = max_sessions
        self._clock = _wall_clock if clock is None else clock
        self._rng = rng
        self._rng_lock = threading.Lock()

    def create_random(self, count: int, ttl_seconds: int) -> ChallengeSession:
        """Create a random-order attempt using this store's injected generator."""
        with self._rng_lock:
            sequence = build_sequence(count, self._rng)
        return self.create(sequence, ttl_seconds)

    def create(self, sequence: Iterable[str], ttl_seconds: int) -> ChallengeSession:
        """Start a new attempt and return it."""
        now = self._clock()
        session = ChallengeSession(
            challenge_id=secrets.token_urlsafe(24),
            sequence=list(sequence),
            expires_at=now + max(5, int(ttl_seconds)),
            created_at=now,
            _clock=self._clock,
        )
        with self._lock:
            self._purge_locked()
            if len(self._sessions) >= self._max_sessions:
                # Drop the oldest rather than refusing service.
                oldest = min(self._sessions.values(), key=lambda s: s.created_at)
                self._sessions.pop(oldest.challenge_id, None)
            self._sessions[session.challenge_id] = session
        return session

    def get(self, challenge_id: str | None) -> ChallengeSession | None:
        """Return a live attempt, or None if it is unknown or expired."""
        if not challenge_id:
            return None
        with self._lock:
            self._purge_locked()
            session = self._sessions.get(challenge_id)
            if session is None:
                return None
            if session.expired:
                self._sessions.pop(challenge_id, None)
                return None
            return session

    def discard(self, challenge_id: str | None) -> None:
        """Delete an attempt and the embeddings it was holding."""
        if not challenge_id:
            return
        with self._lock:
            session = self._sessions.pop(challenge_id, None)
        if session is not None:
            session.embeddings.clear()

    def clear(self) -> None:
        """Forget everything (tests, and ``flask face-reindex``)."""
        with self._lock:
            self._sessions.clear()

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._sessions)

    def _purge_locked(self) -> None:
        """Drop expired attempts. Caller holds the lock."""
        now = self._clock()
        stale = [cid for cid, s in self._sessions.items() if s.expires_at < now]
        for cid in stale:
            session = self._sessions.pop(cid, None)
            if session is not None:
                session.embeddings.clear()


#: The process-wide store.
challenge_store = ChallengeStore()
