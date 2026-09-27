"""Credential-free deployment manifest validation, not a live deploy smoke test."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml


def validate(root: Path) -> None:
    vercel: dict[str, Any] = json.loads((root / "vercel.json").read_text())
    render: dict[str, Any] = yaml.safe_load((root / "render.yaml").read_text())
    assert vercel["framework"] == "flask", "Vercel must use Flask"
    assert "wsgi.py" in vercel["functions"], "Vercel entry point missing"
    assert (root / "wsgi.py").is_file()
    assert "download_model.py buffalo_sc" in vercel["buildCommand"]
    assert vercel["buildCommand"].startswith(
        "python verify/release_gate.py --provider vercel && "
    ), "Vercel must fail closed before build"
    service = next(s for s in render["services"] if s["name"] == "facelogin")
    assert (
        service["healthCheckPath"] == "/api/ready"
    ), "Use readiness, not lightweight liveness"
    assert service["startCommand"].strip() == "python serve.py"
    assert (root / "serve.py").is_file()
    assert "requirements.txt" in service["buildCommand"]
    assert "download_model.py buffalo_sc" in service["buildCommand"]
    render_commands = service["buildCommand"].strip().splitlines()
    assert render_commands[0].strip() == (
        "python verify/release_gate.py --provider render &&"
    ), "Render must fail closed before build"
    assert all(line.rstrip().endswith("&&") for line in render_commands[:-1])
    env = {item["key"]: item for item in service["envVars"]}
    for secret in ["SECRET_KEY", "DATABASE_URL"]:
        assert (
            env[secret].get("sync") is False and "value" not in env[secret]
        ), "Do not commit deployment credentials"
    assert env["SESSION_COOKIE_SECURE"]["value"] == "true"
    assert env["FLASK_ENV"]["value"] == "production"
    for path in [
        "verify/download_model.py",
        "verify/release_gate.py",
        "verify/patch_skimage_for_vercel.py",
        "requirements.txt",
        "requirements-face.txt",
        "database/schema.sql",
        "database/migrate_existing.sql",
    ]:
        assert (root / path).is_file(), f"Missing deployment input: {path}"
    ignored = (root / ".vercelignore").read_text().splitlines()
    assert "tests/" in ignored and ".env" in ignored


if __name__ == "__main__":
    validate(Path(__file__).resolve().parents[1])
    print(
        "Deployment manifest checks passed (no production credentials or network writes)."
    )
