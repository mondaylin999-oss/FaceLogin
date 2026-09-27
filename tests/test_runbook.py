from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = ROOT / "deploy" / "RUNBOOK.md"


def test_runbook_covers_all_required_incidents_and_verification():
    document = RUNBOOK.read_text(encoding="utf-8")
    for heading in (
        "Model failure",
        "Database outage or exhaustion",
        "Secret exposure",
        "Biometric incident",
        "Failed deployment",
        "Rollback",
        "Closure and follow-up",
    ):
        assert f"## {heading}" in document
    for marker in (
        "explicit approval",
        "INCIDENT_SAFE_MODE=true",
        "password/passkey",
        "Application rollback does not reverse migrations",
        "Do not undo secret rotation",
        "Unknown/missing monitoring must not close",
        "flag alone",
        "not complete biometric containment",
    ):
        assert marker in document


def test_runbook_relative_links_resolve():
    document = RUNBOOK.read_text(encoding="utf-8")
    targets = re.findall(r"\[[^\]]+\]\(([^)]+)\)", document)
    assert targets
    for target in targets:
        assert not target.startswith(("http:", "https:"))
        assert (RUNBOOK.parent / target).resolve().exists()


def test_runbook_commands_match_registered_cli_and_is_discoverable():
    from app import create_app

    app = create_app("testing")
    assert "db-check" in app.cli.commands
    document = RUNBOOK.read_text(encoding="utf-8")
    assert "flask --app app db-check" in document
    assert "Never use `init-db --drop`" in document
    assert "[operational runbook](RUNBOOK.md)" in (ROOT / "deploy/README.md").read_text(
        encoding="utf-8"
    )
