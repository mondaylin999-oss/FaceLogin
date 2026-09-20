from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class AppVersionMetadata:
    """Release metadata for the running application instance."""

    version: str
    git_commit: str
    build_time: str
    deployment_platform: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "git_commit": self.git_commit,
            "build_time": self.build_time,
            "deployment_platform": self.deployment_platform,
        }


def get_app_version_metadata(config: Mapping[str, Any] | None = None) -> AppVersionMetadata:
    """Return application version metadata from config or environment values."""
    config_map = dict(config or {})

    version = (
        config_map.get("APP_VERSION")
        or config_map.get("VERSION")
        or "0.1.0"
    )
    git_commit = (
        config_map.get("APP_GIT_COMMIT")
        or config_map.get("GIT_COMMIT")
        or "unknown"
    )
    build_time = (
        config_map.get("APP_BUILD_TIME")
        or config_map.get("BUILD_TIME")
        or "unknown"
    )
    deployment_platform = (
        config_map.get("APP_DEPLOYMENT_PLATFORM")
        or config_map.get("DEPLOYMENT_PLATFORM")
        or config_map.get("ENVIRONMENT_CAPABILITIES", {}).get("platform")
        or "local"
    )

    return AppVersionMetadata(
        version=str(version),
        git_commit=str(git_commit),
        build_time=str(build_time),
        deployment_platform=str(deployment_platform),
    )
