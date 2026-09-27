import json
from pathlib import Path

import pytest

from verify import synthetic_production as synthetic


class FlaskTransport:
    def __init__(self, app):
        self.client = app.test_client()

    def request(self, method, path, *, data=None, headers=None):
        response = self.client.open(path, method=method, data=data, headers=headers)
        return response.status_code, response.headers, response.data


def test_real_app_checks_are_non_destructive(strict_app):
    from extensions import db as database
    from models.user import User
    from models.login_log import LoginLog
    from models.security_event import SecurityEvent

    before = (User.query.count(), LoginLog.query.count(), SecurityEvent.query.count())
    report = synthetic.run_checks(FlaskTransport(strict_app))
    assert report["passed"]
    assert len(report["checks"]) == 8
    assert before == (
        User.query.count(),
        LoginLog.query.count(),
        SecurityEvent.query.count(),
    )
    assert set(report) == {"event", "passed", "checks"}
    assert all(
        set(item) == {"check", "passed", "latency_ms"} for item in report["checks"]
    )
    database.session.remove()


def test_incident_mode_counts_as_valid_face_fallback(strict_app):
    strict_app.config["INCIDENT_SAFE_MODE"] = True
    assert synthetic.run_checks(FlaskTransport(strict_app))["passed"]


def test_missing_csrf_enforcement_is_a_failure(app):
    report = synthetic.run_checks(FlaskTransport(app))
    assert not report["passed"]
    assert (
        next(item for item in report["checks"] if item["check"] == "csrf_rejection")[
            "passed"
        ]
        is False
    )


def test_network_errors_do_not_echo_private_text():
    class Broken:
        def request(self, *args, **kwargs):
            raise RuntimeError("private-password-cookie-token")

    report = synthetic.run_checks(Broken())
    assert not report["passed"]
    assert "private" not in json.dumps(report)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://user:password@example.com",
        "https://example.com/private",
        "https://example.com?token=private",
        "https://example.com:8000",
    ],
)
def test_invalid_origins_rejected(url):
    with pytest.raises(ValueError):
        synthetic.validate_target(url)


def test_private_networks_rejected(monkeypatch):
    monkeypatch.setattr(
        synthetic.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(ValueError):
        synthetic.validate_target("https://example.com")


def test_public_origin_allowed(monkeypatch):
    monkeypatch.setattr(
        synthetic.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("8.8.8.8", 443))],
    )
    assert synthetic.validate_target("https://example.com/") == "https://example.com"


def test_configuration_error_output_is_safe(monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["synthetic_production.py", "--url", "https://private:password@example.com"],
    )
    assert synthetic.main() == 2
    assert "password" not in capsys.readouterr().out


def test_workflow_is_pinned_and_configuration_gated():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github/workflows/synthetic-production.yml"
    ).read_text()
    assert "cron: '*/15 * * * *'" in workflow
    assert "vars.SYNTHETIC_TARGETS_JSON != ''" in workflow
    assert "persist-credentials: false" in workflow
    assert "11d5960a326750d5838078e36cf38b85af677262" in workflow
