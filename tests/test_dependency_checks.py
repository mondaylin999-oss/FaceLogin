"""Offline fixtures validate fail-closed dependency reporting without network."""

from email.message import Message
import json
import subprocess
from types import SimpleNamespace

import pytest

from verify import dependency_checks as checks

POLICY = json.loads((checks.ROOT / "deploy/DEPENDENCY_LICENSES.json").read_text())


def meta(**values):
    result = Message()
    for key, value in values.items():
        result[key.replace("_", "-")] = value
    return result


@pytest.mark.parametrize(
    "values, expected",
    [
        ({"License_Expression": "MIT"}, "MIT"),
        ({"License_Expression": "GPL-3.0-only", "License": "MIT"}, "review-required"),
        ({"License": "MIT"}, "MIT"),
        (
            {"Classifier": "License :: OSI Approved :: MIT License"},
            "classifier: MIT License",
        ),
        (
            {
                "License": "unrecognized",
                "Classifier": "License :: OSI Approved :: MIT License",
            },
            "review-required",
        ),
        (
            {
                "Classifier": "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"
            },
            "review-required",
        ),
        ({}, "review-required"),
    ],
)
def test_license_precedence_and_review(values, expected):
    assert checks.license_state(meta(**values), POLICY) == expected


def test_conflicting_classifier_is_not_ignored():
    value = meta(Classifier="License :: OSI Approved :: MIT License")
    value["Classifier"] = "License :: Other/Proprietary License"
    assert checks.license_state(value, POLICY) == "review-required"


def python_scan(audit=None, audit_status=0, outdated=None, outdated_status=0):
    dist = SimpleNamespace(metadata=meta(Name="fixture", License="MIT"), version="1.0")
    if audit is None:
        audit = {"dependencies": [{"name": "fixture", "version": "1.0", "vulns": []}]}
    calls = []

    def runner(args):
        calls.append(args)
        return (
            (audit_status, audit)
            if "pip_audit" in args
            else (outdated_status, outdated if outdated is not None else [])
        )

    report = checks.python_report(POLICY, runner=runner, distributions=lambda: [dist])
    assert len(calls) == 2  # Outdated scan still runs after a vulnerability failure.
    return report


def test_clean_scan_and_advisory_only_outdated():
    report = python_scan(
        outdated=[{"name": "fixture", "version": "1.0", "latest_version": "2.0"}]
    )
    assert checks.exit_status(report) == 0
    assert report["outdated"][0]["latest"] == "2.0"


def test_vulnerability_gate_reports_safe_fields():
    report = python_scan(
        {
            "dependencies": [
                {
                    "name": "fixture",
                    "version": "1.0",
                    "vulns": [
                        {
                            "id": "CVE-2026-1234",
                            "fix_versions": ["2.0"],
                            "description": "secret-never-copy",
                        }
                    ],
                }
            ]
        },
        1,
    )
    assert checks.exit_status(report) == 1
    assert "secret-never-copy" not in json.dumps(report)


@pytest.mark.parametrize(
    "audit, status",
    [
        ({"dependencies": []}, 0),
        ({"dependencies": [{"name": "other", "version": "1.0", "vulns": []}]}, 0),
        (
            {
                "dependencies": [
                    {
                        "name": "fixture",
                        "version": "1.0",
                        "skip_reason": "network secret",
                        "vulns": [],
                    }
                ]
            },
            0,
        ),
        ({"dependencies": [{"name": "fixture", "version": "1.0", "vulns": []}]}, 1),
        ({"bad": "data"}, 0),
    ],
)
def test_incomplete_and_inconsistent_audits_fail(audit, status):
    report = python_scan(audit, status)
    assert checks.exit_status(report) == 2
    assert report["errors"] == ["vulnerability-scan-failed"]
    assert "network secret" not in json.dumps(report)


def test_outdated_scan_error_blocks():
    assert (
        checks.exit_status(python_scan(outdated={"error": "private-index-secret"})) == 2
    )


@pytest.mark.parametrize(
    "value",
    ["https://user:secret@example.com", "file:///private", "bad\nvalue", "", None],
)
def test_untrusted_metadata_rejected(value):
    with pytest.raises(ValueError):
        checks.safe(value)


def test_license_review_blocks_and_empty_inventory_fails():
    report = python_scan()
    report["inventory"][0]["license"] = "review-required"
    assert checks.exit_status(report) == 1
    with pytest.raises(ValueError):
        checks.python_report(POLICY, distributions=lambda: [])


@pytest.mark.parametrize(
    "audit, status, expected",
    [
        ({"metadata": {"dependencies": {"total": 1}}, "vulnerabilities": {}}, 0, 0),
        (
            {
                "metadata": {"dependencies": {"total": 1}},
                "vulnerabilities": {"axe-core": {"severity": "high"}},
            },
            1,
            1,
        ),
        ({"metadata": {"dependencies": {"total": 0}}, "vulnerabilities": {}}, 0, 2),
        ({"error": "secret"}, 1, 2),
    ],
)
def test_npm_scan(monkeypatch, audit, status, expected):
    monkeypatch.setattr(checks.shutil, "which", lambda _: "npm")

    def runner(args):
        return (
            (status, audit)
            if "audit" in args
            else (1, {"axe-core": {"current": "4.13.0", "latest": "5.0.0"}})
        )

    report = checks.npm_report(POLICY, runner=runner)
    assert checks.exit_status(report) == expected
    assert report["outdated"][0]["latest"] == "5.0.0"
    assert "secret" not in json.dumps(report)


@pytest.mark.parametrize(
    "status, output, error",
    [
        (2, "{}", "private-index-secret"),
        (0, "not-json", ""),
        (0, "[]", "WARNING: private-index-secret"),
    ],
)
def test_command_errors_do_not_echo_scanner_output(monkeypatch, status, output, error):
    monkeypatch.setattr(
        checks.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=status, stdout=output, stderr=error
        ),
    )
    with pytest.raises(ValueError) as caught:
        checks.command(["synthetic-scanner"])
    assert "private-index-secret" not in str(caught.value)


def test_timeout_is_reported_without_raw_details():
    def runner(args):
        raise subprocess.TimeoutExpired("private-index-secret", 180)

    dist = SimpleNamespace(metadata=meta(Name="fixture", License="MIT"), version="1.0")
    report = checks.python_report(POLICY, runner=runner, distributions=lambda: [dist])
    assert checks.exit_status(report) == 2
    assert report["errors"] == ["vulnerability-scan-failed", "outdated-scan-failed"]
    assert "private-index-secret" not in json.dumps(report)


def test_npm_outdated_error_blocks(monkeypatch):
    monkeypatch.setattr(checks.shutil, "which", lambda _: "npm")

    def runner(args):
        if "audit" in args:
            return 0, {
                "metadata": {"dependencies": {"total": 1}},
                "vulnerabilities": {},
            }
        return 1, {"error": "private-index-secret"}

    report = checks.npm_report(POLICY, runner=runner)
    assert checks.exit_status(report) == 2
    assert "private-index-secret" not in json.dumps(report)
