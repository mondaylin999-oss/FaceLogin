"""Smoke regression tests use disposable application state, not hosted services."""

import json
from pathlib import Path

import pytest
import yaml

from verify import deployment_smoke as smoke


class Transport:
    def __init__(self, app):
        self.client = app.test_client()
        self.calls = []

    def request(self, method, path):
        self.calls.append((method, path))
        response = self.client.open(path, method=method, base_url="https://localhost")
        return response.status_code, response.headers, response.data


def test_smoke_is_get_only_and_preserves_database(strict_app):
    from models.user import User
    from models.face_data import FaceData
    from models.login_log import LoginLog
    from models.session_record import SessionRecord

    strict_app.config["SESSION_COOKIE_SECURE"] = True
    models = [User, FaceData, LoginLog, SessionRecord]
    before = [model.query.count() for model in models]
    client = Transport(strict_app)
    result = smoke.run_checks(client)
    assert result["passed"], result
    assert result["face_mode"] == "available"
    assert len(result["checks"]) == 5
    assert all(method == "GET" for method, _ in client.calls)
    assert [model.query.count() for model in models] == before


def test_incident_fallback_is_explicit(strict_app):
    strict_app.config.update(SESSION_COOKIE_SECURE=True, INCIDENT_SAFE_MODE=True)
    result = smoke.run_checks(Transport(strict_app))
    assert result["passed"]
    assert result["face_mode"] == "disabled"


@pytest.mark.parametrize(
    "path, status",
    [("/api/ready", 503), ("/api/live", 302), ("/login", 500), ("/face/login", 200)],
)
def test_bad_deploy_responses_fail_without_leaking_body(strict_app, path, status):
    strict_app.config["SESSION_COOKIE_SECURE"] = True
    client = Transport(strict_app)
    original = client.request

    def request(method, target):
        if target == path:
            return status, {}, b"private-password-token-cookie"
        return original(method, target)

    client.request = request
    result = smoke.run_checks(client)
    assert not result["passed"]
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize(
    "header",
    [
        "Content-Security-Policy",
        "Strict-Transport-Security",
        "Cache-Control",
        "X-Content-Type-Options",
        "X-Frame-Options",
        "Referrer-Policy",
    ],
)
def test_missing_headers_fail(strict_app, header):
    strict_app.config["SESSION_COOKIE_SECURE"] = True
    response = strict_app.test_client().get("/login", base_url="https://localhost")
    headers = dict(response.headers)
    assert smoke.secure_headers(headers)
    headers.pop(header)
    assert not smoke.secure_headers(headers)


def test_network_failure_is_safe():
    class Broken:
        def request(self, *args):
            raise RuntimeError("private-database-credential")

    result = smoke.run_checks(Broken())
    assert not result["passed"]
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize(
    "header, value",
    [
        ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'"),
        ("Content-Security-Policy", "default-src *; default-src 'self'"),
        ("Strict-Transport-Security", "max-age=0"),
        ("Cache-Control", "not-no-store"),
    ],
)
def test_weakened_headers_fail(strict_app, header, value):
    strict_app.config["SESSION_COOKIE_SECURE"] = True
    headers = dict(strict_app.test_client().get("/login").headers)
    headers[header] = value
    assert not smoke.secure_headers(headers)


def test_configuration_failure_is_safe(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["smoke", "--url", "https://example.com"])

    def broken(origin):
        raise ValueError("private-token-credential")

    monkeypatch.setattr(smoke, "HttpClient", broken)
    assert smoke.main() == 2
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output)["passed"] is False


def test_workflow_uses_trusted_main_and_configured_urls():
    source = (
        Path(__file__).resolve().parents[1] / ".github/workflows/deployment-smoke.yml"
    ).read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {
        "deployment_status",
        "repository_dispatch",
        "workflow_dispatch",
    }
    assert workflow["permissions"] == {"contents": "read"}
    steps = workflow["jobs"]["smoke"]["steps"]
    assert steps[0]["with"] == {"ref": "main", "persist-credentials": "false"}
    assert "client_payload" not in steps[1]["run"]
    assert "SMOKE_TARGETS_JSON" in source
    assert "secrets." not in source
