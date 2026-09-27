"""Typed domain models for FaceLogin service contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING
from flask import Response

if TYPE_CHECKING:
    from models.user import User


@dataclass(frozen=True)
class AuthResult:
    """Outcome of an authentication or registration attempt."""

    ok: bool
    user: User | None = None
    message: str = ""
    code: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "code": self.code,
            "user_id": getattr(self.user, "id", None),
        }


@dataclass(frozen=True)
class EnrollmentProgress:
    """How far through enrolment a user is."""

    captured: int
    required: int
    target: int
    can_finish: bool

    def to_dict(self) -> dict[str, int | bool]:
        return {
            "captured": self.captured,
            "required": self.required,
            "target": self.target,
            "can_finish": self.can_finish,
        }


@dataclass(frozen=True)
class MatchResult:
    """The outcome of an identification attempt."""

    matched: bool
    user_id: int | None
    distance: float | None
    runner_up_distance: float | None
    reason: str

    @property
    def confidence(self) -> float | None:
        if self.distance is None:
            return None
        return max(0.0, min(1.0, 1.0 - self.distance))

    def to_dict(self) -> dict[str, Any]:
        return {
            "matched": self.matched,
            "user_id": self.user_id,
            "distance": self.distance,
            "runner_up_distance": self.runner_up_distance,
            "reason": self.reason,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class LivenessEvaluation:
    """Typed result for a single liveness challenge evaluation."""

    passed: bool
    message: str

    def to_dict(self) -> dict[str, bool | str]:
        return {"passed": self.passed, "message": self.message}


@dataclass(frozen=True)
class ApiSuccess:
    """Typed success payload for JSON API responses."""

    message: str = ""
    status: int = 200
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        body = {"success": True, "message": self.message}
        body.update(self.payload)
        return body

    def as_response(self) -> tuple[Response, int]:
        from flask import jsonify

        return jsonify(self.to_dict()), self.status


@dataclass(frozen=True)
class ApiError:
    """Typed error payload for JSON API responses."""

    message: str
    code: str | None = None
    status: int = 400
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"success": False, "message": self.message}
        if self.code:
            body["code"] = self.code
        body.update(self.payload)
        return body

    def as_response(self) -> tuple[Response, int]:
        from flask import jsonify

        return jsonify(self.to_dict()), self.status


__all__ = [
    "ApiError",
    "ApiSuccess",
    "AuthResult",
    "EnrollmentProgress",
    "LivenessEvaluation",
    "MatchResult",
]
