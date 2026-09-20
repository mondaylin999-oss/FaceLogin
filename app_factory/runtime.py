from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app_factory.environment import detect_environment_capabilities
from app_factory.features import resolve_feature_flags
from app_factory.version import get_app_version_metadata


@dataclass(frozen=True)
class RuntimeContext:
    """Single object representing the effective runtime environment."""

    capabilities: Any
    feature_flags: Any
    version: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.capabilities.platform,
            "capabilities": self.capabilities.to_dict(),
            "feature_flags": self.feature_flags.to_dict(),
            "version": self.version.to_dict(),
        }


def resolve_runtime_context(
    config: Mapping[str, Any] | None = None,
    env: Mapping[str, Any] | None = None,
    app_name: str | None = None,
) -> RuntimeContext:
    """Resolve environment, feature, and version metadata from one call site."""
    config_map = dict(config or {})
    caps = detect_environment_capabilities(env=env or {}, app_name=app_name)
    flags = resolve_feature_flags(config_map, caps.to_dict())
    version = get_app_version_metadata(config_map)
    return RuntimeContext(capabilities=caps, feature_flags=flags, version=version)
