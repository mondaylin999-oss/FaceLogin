from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class EnvironmentCapabilities:
    """Operating and deployment capabilities exposed to the app runtime."""

    platform: str
    is_local: bool = False
    is_serverless: bool = False
    is_testing: bool = False
    is_vercel: bool = False
    is_render: bool = False
    supports_persistent_filesystem: bool = False
    supports_file_writes: bool = False
    supports_temp_files: bool = True
    supports_network: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "is_local": self.is_local,
            "is_serverless": self.is_serverless,
            "is_testing": self.is_testing,
            "is_vercel": self.is_vercel,
            "is_render": self.is_render,
            "supports_persistent_filesystem": self.supports_persistent_filesystem,
            "supports_file_writes": self.supports_file_writes,
            "supports_temp_files": self.supports_temp_files,
            "supports_network": self.supports_network,
        }


def detect_environment_capabilities(env: Mapping[str, Any] | None = None, app_name: str | None = None) -> EnvironmentCapabilities:
    """Detect the runtime environment and available filesystem capabilities.

    The detection intentionally distinguishes the deployment platform from the app's
    configured Flask environment. A test run can still be deployed to Vercel in a
    CI runner, so the platform remains "vercel" while is_testing is also true.
    """
    values = dict(os.environ if env is None else env)
    env_name = (values.get("ENV_NAME") or values.get("FLASK_ENV") or "").strip().lower()
    is_testing = bool(
        values.get("TESTING")
        or values.get("PYTEST_CURRENT_TEST")
        or env_name in {"testing", "test"}
        or app_name == "testing"
    )

    vercel = values.get("VERCEL") not in {None, "", "0", "false", "False"}
    render = values.get("RENDER") not in {None, "", "0", "false", "False"}

    if vercel:
        platform = "vercel"
        is_serverless = True
        is_local = False
        is_vercel = True
        is_render = False
        supports_persistent_filesystem = False
        supports_file_writes = False
    elif render:
        platform = "render"
        is_serverless = True
        is_local = False
        is_vercel = False
        is_render = True
        supports_persistent_filesystem = False
        supports_file_writes = False
    else:
        platform = "local"
        is_serverless = False
        is_local = True
        is_vercel = False
        is_render = False
        supports_persistent_filesystem = not is_testing
        supports_file_writes = not is_testing

    return EnvironmentCapabilities(
        platform=platform,
        is_local=is_local,
        is_serverless=is_serverless,
        is_testing=is_testing,
        is_vercel=is_vercel,
        is_render=is_render,
        supports_persistent_filesystem=supports_persistent_filesystem,
        supports_file_writes=supports_file_writes,
        supports_temp_files=True,
        supports_network=True,
    )
