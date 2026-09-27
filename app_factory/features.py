from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class FeatureFlags:
    """Runtime-enabled feature toggles for the application."""

    face_login: bool
    face_enrollment: bool
    liveness: bool
    image_retention: bool
    password_login: bool
    experimental: bool

    def to_dict(self) -> dict[str, bool]:
        return {
            "face_login": self.face_login,
            "face_enrollment": self.face_enrollment,
            "liveness": self.liveness,
            "image_retention": self.image_retention,
            "password_login": self.password_login,
            "experimental": self.experimental,
        }


def resolve_feature_flags(
    config: Mapping[str, Any] | None = None,
    capabilities: Mapping[str, Any] | None = None,
) -> FeatureFlags:
    """Resolve the effective feature flags from config and runtime capabilities."""
    config_map = dict(config or {})
    capabilities_map = dict(capabilities or {})

    face_login = _coerce_bool(config_map.get("FEATURE_FACE_LOGIN_ENABLED", True))
    if _coerce_bool(config_map.get("INCIDENT_SAFE_MODE", False)):
        face_login = False
    face_enrollment = _coerce_bool(
        config_map.get("FEATURE_FACE_ENROLLMENT_ENABLED", True)
    )
    password_login = _coerce_bool(
        config_map.get("FEATURE_PASSWORD_LOGIN_ENABLED", True)
    )
    liveness = _coerce_bool(
        config_map.get(
            "FEATURE_LIVENESS_ENABLED", config_map.get("LIVENESS_ENABLED", True)
        )
    )
    image_retention = _coerce_bool(
        config_map.get(
            "FEATURE_IMAGE_RETENTION_ENABLED",
            config_map.get("STORE_FACE_IMAGES", False),
        )
    )
    experimental = _coerce_bool(config_map.get("FEATURE_EXPERIMENTAL_ENABLED", False))

    if not _coerce_bool(
        capabilities_map.get("supports_persistent_filesystem", True), True
    ):
        image_retention = False
    if not _coerce_bool(capabilities_map.get("supports_file_writes", True), True):
        image_retention = False

    platform = str(capabilities_map.get("platform", "")).strip().lower()
    is_serverless = _coerce_bool(
        capabilities_map.get("is_serverless", False), False
    ) or platform in {"vercel", "render"}
    if is_serverless:
        experimental = False

    return FeatureFlags(
        face_login=face_login,
        face_enrollment=face_enrollment,
        liveness=liveness,
        image_retention=image_retention,
        password_login=password_login,
        experimental=experimental,
    )
