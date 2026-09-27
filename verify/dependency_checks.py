"""Read-only dependency gates; no upgrades, credentials, raw scanner logs or PII."""

from __future__ import annotations

import argparse
from importlib import metadata
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def safe(value, kind="version"):
    pattern = (
        r"(?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+"
        if kind == "name"
        else r"[A-Za-z0-9.+!_=-]+"
    )
    if (
        not isinstance(value, str)
        or len(value) > 180
        or not re.fullmatch(pattern, value)
    ):
        raise ValueError("Invalid package metadata")
    return value


def command(args):
    result = subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, timeout=180, check=False
    )
    if result.returncode not in (0, 1) or re.search(
        r"\b(warn(?:ing)?|error)\b", result.stderr, re.IGNORECASE
    ):
        raise ValueError("Scanner failed")
    return result.returncode, json.loads(result.stdout)


def license_state(meta, policy):
    # New SPDX metadata is authoritative over deprecated free-text/classifiers.
    expression = meta.get("License-Expression")
    if expression:
        return expression if expression in policy["python"] else "review-required"
    label = meta.get("License")
    if label in policy["python"]:
        return label
    if label and label != "UNKNOWN":
        return "review-required"
    classifiers = [
        value
        for value in meta.get_all("Classifier", [])
        if value.startswith("License ::")
    ]
    if any(
        not value.startswith("License :: OSI Approved :: ") for value in classifiers
    ):
        return "review-required"
    labels = [
        value.removeprefix("License :: OSI Approved :: ")
        for value in classifiers
        if value.startswith("License :: OSI Approved :: ")
    ]
    if labels and all(label in policy["python_classifiers"] for label in labels):
        return "classifier: " + "; ".join(sorted(set(labels)))
    return "review-required"


def python_report(policy, runner=command, distributions=metadata.distributions):
    inventory = []
    for dist in distributions():
        inventory.append(
            {
                "name": safe(dist.metadata["Name"], "name"),
                "version": safe(dist.version),
                "license": license_state(dist.metadata, policy),
            }
        )
    if not inventory:
        raise ValueError("Empty inventory")
    report = {
        "ecosystem": "python",
        "inventory": sorted(inventory, key=lambda item: item["name"].lower()),
        "vulnerabilities": [],
        "outdated": [],
        "errors": [],
    }
    try:
        status, audit = runner(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--local",
                "--strict",
                "--format",
                "json",
                "--desc",
                "off",
                "--aliases",
                "off",
                "--progress-spinner",
                "off",
            ]
        )
        dependencies = audit["dependencies"]
        if not isinstance(dependencies, list) or not dependencies:
            raise ValueError("Empty audit")

        def normalize(name):
            return re.sub(r"[-_.]+", "-", name).lower()

        expected = {(normalize(item["name"]), item["version"]) for item in inventory}
        actual = {
            (normalize(safe(item["name"], "name")), safe(item["version"]))
            for item in dependencies
        }
        if expected != actual:
            raise ValueError("Incomplete audit inventory")
        for package in dependencies:
            if "skip_reason" in package:
                raise ValueError("Incomplete audit")
            for vuln in package["vulns"]:
                report["vulnerabilities"].append(
                    {
                        "name": safe(package["name"], "name"),
                        "version": safe(package["version"]),
                        "id": safe(vuln["id"]),
                        "fix_versions": [
                            safe(version) for version in vuln["fix_versions"]
                        ],
                    }
                )
        if bool(report["vulnerabilities"]) != bool(status):
            raise ValueError("Inconsistent audit exit")
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired):
        report["errors"].append("vulnerability-scan-failed")
    try:
        status, outdated = runner(
            [
                sys.executable,
                "-m",
                "pip",
                "list",
                "--outdated",
                "--format=json",
                "--disable-pip-version-check",
            ]
        )
        if status != 0 or not isinstance(outdated, list):
            raise ValueError("Outdated scan failed")
        report["outdated"] = [
            {
                "name": safe(item["name"], "name"),
                "version": safe(item["version"]),
                "latest": safe(item["latest_version"]),
            }
            for item in outdated
        ]
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired):
        report["errors"].append("outdated-scan-failed")
    return report


def npm_report(policy, runner=command):
    prefix = ROOT / "tests/browser_tools"
    lock = json.loads((prefix / "package-lock.json").read_text())
    inventory = []
    for path, package in lock["packages"].items():
        if not path:
            continue
        name = path.split("node_modules/")[-1]
        license_value = package.get("license")
        inventory.append(
            {
                "name": safe(name, "name"),
                "version": safe(package["version"]),
                "license": (
                    license_value
                    if license_value in policy["npm_test_tools"]
                    else "review-required"
                ),
            }
        )
    if not inventory:
        raise ValueError("Empty npm inventory")
    report = {
        "ecosystem": "npm-test-tools",
        "inventory": inventory,
        "vulnerabilities": [],
        "outdated": [],
        "errors": [],
    }
    executable = shutil.which("npm")
    if executable is None:
        raise ValueError("npm missing")
    try:
        status, audit = runner(
            [
                executable,
                "audit",
                "--prefix",
                str(prefix),
                "--json",
                "--audit-level=low",
            ]
        )
        if "error" in audit or "metadata" not in audit:
            raise ValueError("npm audit failed")
        if audit["metadata"]["dependencies"]["total"] < len(inventory):
            raise ValueError("Incomplete npm audit")
        for name, item in audit["vulnerabilities"].items():
            report["vulnerabilities"].append(
                {"name": safe(name, "name"), "severity": safe(item["severity"])}
            )
        if bool(report["vulnerabilities"]) != bool(status):
            raise ValueError("Inconsistent audit exit")
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired):
        report["errors"].append("vulnerability-scan-failed")
    try:
        status, outdated = runner(
            [executable, "outdated", "--prefix", str(prefix), "--json"]
        )
        if (
            not isinstance(outdated, dict)
            or "error" in outdated
            or bool(outdated) != bool(status)
        ):
            raise ValueError("Outdated scan failed")
        report["outdated"] = [
            {
                "name": safe(name, "name"),
                "version": safe(item["current"]),
                "latest": safe(item["latest"]),
            }
            for name, item in outdated.items()
        ]
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired):
        report["errors"].append("outdated-scan-failed")
    return report


def exit_status(report):
    if report["errors"]:
        return 2
    return int(
        bool(
            report["vulnerabilities"]
            or any(item["license"] == "review-required" for item in report["inventory"])
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ecosystem", choices=["python", "npm"], default="python")
    args = parser.parse_args()
    try:
        policy = json.loads((ROOT / "deploy/DEPENDENCY_LICENSES.json").read_text())
        report = (
            python_report(policy) if args.ecosystem == "python" else npm_report(policy)
        )
        print(json.dumps(report, sort_keys=True))
        return exit_status(report)
    except (ValueError, KeyError, TypeError, OSError):
        print(json.dumps({"errors": ["dependency-inventory-failed"]}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
