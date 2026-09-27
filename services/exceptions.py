"""Structured application exceptions for domain and infrastructure failures."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base exception used for domain and infrastructure failures.

    Instances carry a stable error code, a user-safe message, an HTTP status,
    and an optional remediation hint that helps operators or users recover.
    """

    code: str
    safe_message: str
    http_status: int
    remediation_hint: str | None

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        safe_message: str | None = None,
        remediation_hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.safe_message = safe_message or message
        self.http_status = http_status
        self.remediation_hint = remediation_hint

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.safe_message,
            "status": self.http_status,
        }
        if self.remediation_hint:
            payload["hint"] = self.remediation_hint
        return payload

    def __str__(self) -> str:
        return self.safe_message


class ValidationError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=400,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class AuthenticationError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=401,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class AuthorizationError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=403,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class NotFoundError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=404,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class RateLimitError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=429,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class DependencyError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=503,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class ConfigurationError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=500,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class StorageError(AppError):
    def __init__(
        self, code: str, message: str, *, remediation_hint: str | None = None
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=500,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


class FaceRecognitionError(AppError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        remediation_hint: str | None = None,
    ) -> None:
        super().__init__(
            code,
            message,
            http_status=http_status,
            safe_message=message,
            remediation_hint=remediation_hint,
        )


__all__ = [
    "AppError",
    "AuthenticationError",
    "AuthorizationError",
    "ConfigurationError",
    "DependencyError",
    "FaceRecognitionError",
    "NotFoundError",
    "RateLimitError",
    "StorageError",
    "ValidationError",
]
