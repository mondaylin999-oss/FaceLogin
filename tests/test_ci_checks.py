"""Ensure deployment checks reject unsafe manifest changes."""

import json
from pathlib import Path
import re
import shutil

import pytest
import yaml

from verify.ci_checks import validate


@pytest.fixture
def manifests(tmp_path):
    root = Path(__file__).resolve().parents[1]
    for name in [
        "vercel.json",
        "render.yaml",
        ".vercelignore",
        "wsgi.py",
        "serve.py",
        "requirements.txt",
        "requirements-face.txt",
        "verify/download_model.py",
        "verify/release_gate.py",
        "verify/patch_skimage_for_vercel.py",
        "database/schema.sql",
        "database/migrate_existing.sql",
    ]:
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, destination)
    return tmp_path


def test_real_manifests_pass(manifests):
    validate(manifests)


@pytest.mark.parametrize(
    "name", ["ci.yml", "postgres-integration.yml", "browser-e2e.yml"]
)
def test_pr_workflows_have_safe_triggers_and_pinned_actions(name):
    path = Path(__file__).resolve().parents[1] / ".github/workflows" / name
    # BaseLoader preserves GitHub's 'on' key, unlike YAML 1.1 boolean coercion.
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert "pull_request" in workflow["on"]
    trigger = workflow["on"]["pull_request"] or {}
    assert not any(
        key in trigger
        for key in ["paths", "paths-ignore", "branches", "branches-ignore", "types"]
    )
    assert "pull_request_target" not in workflow["on"]
    assert workflow["permissions"] == {"contents": "read"}
    for job in workflow["jobs"].values():
        assert "timeout-minutes" in job
        for step in job["steps"]:
            assert "continue-on-error" not in step
            if "uses" in step:
                assert re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] == "false"
    assert "secrets." not in path.read_text()


@pytest.mark.parametrize(
    "change", ["liveness", "secret", "insecure", "entrypoint", "missing", "gate"]
)
def test_bad_deployment_inputs_fail(manifests, change):
    render = yaml.safe_load((manifests / "render.yaml").read_text())
    service = render["services"][0]
    if change == "liveness":
        service["healthCheckPath"] = "/api/live"
    elif change in {"secret", "insecure"}:
        key = "SECRET_KEY" if change == "secret" else "SESSION_COOKIE_SECURE"
        item = next(item for item in service["envVars"] if item["key"] == key)
        item["value"] = "unsafe"
    elif change == "entrypoint":
        vercel = json.loads((manifests / "vercel.json").read_text())
        vercel["functions"] = {}
        (manifests / "vercel.json").write_text(json.dumps(vercel))
    elif change == "gate":
        service["buildCommand"] = service["buildCommand"].replace(" &&", "")
    else:
        (manifests / "database/migrate_existing.sql").unlink()
    (manifests / "render.yaml").write_text(yaml.safe_dump(render))
    with pytest.raises(AssertionError):
        validate(manifests)
