"""Offline release-gate tests; no real credentials or provider mutations."""

import copy
import hashlib
import hmac
import json
import subprocess
from pathlib import Path

import pytest
import yaml

from verify import release_gate as gate

NOW = 2000000000
COMMIT = "a" * 40
KEY = "synthetic-test-key-not-a-secret-123456789"


def report():
    return {
        "version": 1,
        "provider": "render",
        "target": "srv-test",
        "environment": "production",
        "commit": COMMIT,
        "issued_at": NOW,
        "migration": True,
        "readiness": True,
        "smoke": True,
        "schema_backward_compatible": True,
        "error_rate": {
            "window_start": NOW - 300,
            "window_end": NOW,
            "requests": 100,
            "server_errors": 1,
        },
    }


def environment(data=None, raw=None):
    raw = json.dumps(report() if data is None else data) if raw is None else raw
    return {
        "RELEASE_EVIDENCE_JSON": raw,
        "RELEASE_EVIDENCE_HMAC": hmac.new(
            KEY.encode(), raw.encode(), hashlib.sha256
        ).hexdigest(),
        "RELEASE_GATE_KEY": KEY,
        "RENDER_GIT_COMMIT": COMMIT,
        "RENDER_SERVICE_ID": "srv-test",
        "VERCEL_GIT_COMMIT_SHA": COMMIT,
        "VERCEL_PROJECT_ID": "srv-test",
    }


@pytest.mark.parametrize("provider", ["render", "vercel"])
def test_valid_release(provider):
    data = report()
    data["provider"] = provider
    assert gate.evaluate(environment(data), provider, NOW) == "allowed"


@pytest.mark.parametrize(
    "field", ["migration", "readiness", "smoke", "schema_backward_compatible"]
)
@pytest.mark.parametrize("value", [False, None, "true", 1])
def test_failed_or_nonboolean_checks_block(field, value):
    data = report()
    data[field] = value
    assert gate.evaluate(environment(data), "render", NOW) == "checks_failed"


@pytest.mark.parametrize(
    "field, value",
    [
        ("commit", "b" * 40),
        ("commit", "a" * 7),
        ("target", "other-service"),
        ("provider", "vercel"),
        ("environment", "preview"),
    ],
)
def test_release_binding(field, value):
    data = report()
    data[field] = value
    assert gate.evaluate(environment(data), "render", NOW) == "release_mismatch"


@pytest.mark.parametrize("issued", [NOW - 901, NOW + 1, True, "yesterday", None])
def test_expired_or_future_report(issued):
    data = report()
    data["issued_at"] = issued
    assert gate.evaluate(environment(data), "render", NOW) == "stale_evidence"


@pytest.mark.parametrize(
    "field, value",
    [
        ("window_start", NOW - 299),
        ("window_start", NOW - 901),
        ("window_end", NOW + 1),
        ("window_end", NOW - 61),
        ("requests", 99),
        ("requests", True),
        ("server_errors", -1),
        ("server_errors", 101),
        ("server_errors", "0"),
    ],
)
def test_invalid_metrics_fail_closed(field, value):
    data = report()
    data["error_rate"][field] = value
    assert gate.evaluate(environment(data), "render", NOW) == "invalid_metrics"


def test_error_rate_blocks():
    data = report()
    data["error_rate"]["server_errors"] = 2
    assert gate.evaluate(environment(data), "render", NOW) == "error_rate_failed"


@pytest.mark.parametrize(
    "field", ["RELEASE_GATE_KEY", "RELEASE_EVIDENCE_JSON", "RELEASE_EVIDENCE_HMAC"]
)
def test_missing_credentials_fail(field):
    env = environment()
    env.pop(field)
    assert gate.evaluate(env, "render", NOW) != "allowed"


@pytest.mark.parametrize("raw", ["null", "[]", "{", '{"version":1,"version":1}'])
def test_malformed_signed_evidence(raw):
    assert gate.evaluate(environment(raw=raw), "render", NOW) == "invalid_evidence"


def test_tampering_fails():
    env = environment()
    env["RELEASE_EVIDENCE_JSON"] += " "
    assert gate.evaluate(env, "render", NOW) == "invalid_signature"


@pytest.mark.parametrize("value", [True, "1", 2, None])
def test_version_is_strict(value):
    data = report()
    data["version"] = value
    assert gate.evaluate(environment(data), "render", NOW) == "invalid_evidence"


@pytest.mark.parametrize("value", [None, [], "success"])
def test_missing_metrics_are_not_success(value):
    data = report()
    data["error_rate"] = value
    assert gate.evaluate(environment(data), "render", NOW) == "invalid_metrics"


def test_cli_success(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["gate", "--provider", "render"])
    monkeypatch.setattr(gate.os, "environ", environment())
    monkeypatch.setattr(gate.time, "time", lambda: NOW)
    assert gate.main() == 0
    assert json.loads(capsys.readouterr().out) == {
        "event": "deployment.promotion_gate",
        "allowed": True,
        "reason": "allowed",
    }


def test_oversized_evidence_fails():
    assert gate.evaluate(environment(raw="x" * 16385), "render", NOW) != "allowed"


def test_cli_never_prints_input(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["gate", "--provider", "render"])
    monkeypatch.setattr(gate.os, "environ", {"RELEASE_GATE_KEY": "private-password"})
    assert gate.main() == 1
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output)["allowed"] is False


def test_render_gate_failure_cannot_fall_through():
    root = Path(__file__).resolve().parents[1]
    commands = yaml.safe_load((root / "render.yaml").read_text())["services"][0][
        "buildCommand"
    ]
    # Exercise shell chaining without executing pip, the gate, or model downloads.
    lines = commands.strip().splitlines()
    synthetic = "\n".join(
        ["exit 1 &&"]
        + ["echo MUST_NOT_RUN &&"] * (len(lines) - 2)
        + ["echo MUST_NOT_RUN"]
    )
    # Structural assertions are portable; subprocess uses bash only when present.
    assert all(line.rstrip().endswith("&&") for line in lines[:-1])
    import shutil

    bash = shutil.which("bash")
    if bash:
        result = subprocess.run([bash, "-c", synthetic], capture_output=True, text=True)
        assert result.returncode != 0
        assert "MUST_NOT_RUN" not in result.stdout


def test_vercel_gate_is_first_and_chained():
    root = Path(__file__).resolve().parents[1]
    commands = json.loads((root / "vercel.json").read_text())["buildCommand"]
    assert (
        commands.split(" && ")[0] == "python verify/release_gate.py --provider vercel"
    )


def test_missing_target_identity_blocks():
    for field in ("RENDER_GIT_COMMIT", "RENDER_SERVICE_ID"):
        env = copy.copy(environment())
        env.pop(field)
        assert gate.evaluate(env, "render", NOW) == "release_mismatch"
