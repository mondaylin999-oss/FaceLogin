import json
import traceback

import pytest
from sqlalchemy.exc import OperationalError

from startup_errors import StartupFailure, classify_startup_failure, startup_phase


@pytest.mark.parametrize(
    "phase,error,category",
    [
        ("configuration", ValueError("private-setting"), "configuration"),
        ("filesystem", PermissionError("private-path"), "filesystem"),
        ("dependency", ModuleNotFoundError("private-module"), "dependency"),
        ("model", RuntimeError("private-model"), "model"),
        (
            "dependency",
            OperationalError("private-sql", {}, Exception("private-password")),
            "database",
        ),
    ],
)
def test_classification_emits_only_safe_fields(phase, error, category, capsys):
    with pytest.raises(StartupFailure) as captured:
        with startup_phase(phase):
            raise error
    failure = captured.value
    assert failure.category == category
    payload = json.loads(capsys.readouterr().err)
    assert payload["code"] == f"startup.{category}"
    assert payload["fatal"] is True
    assert payload["remediation"]
    assert "private" not in json.dumps(payload)
    assert "private" not in "".join(traceback.format_exception(failure))


def test_wrapped_missing_model_dependency_is_classified():
    error = RuntimeError("private-error")
    error.__cause__ = ImportError("private-library")
    assert classify_startup_failure(error, "model").category == "dependency"


def test_factory_configuration_failure_is_classified(monkeypatch, capsys):
    from app_factory import factory

    def invalid(app):
        raise ValueError("postgresql://private:password@host/db")

    monkeypatch.setattr(factory, "validate_app_config", invalid)
    with pytest.raises(StartupFailure, match="startup.configuration"):
        factory.create_app("testing")
    assert "private" not in capsys.readouterr().err


def test_model_failure_is_nonfatal_and_safe(app, monkeypatch, capsys):
    from app_factory.lifecycle import preload_face_model
    from services.face_service import get_face_service

    def unavailable():
        raise RuntimeError("private-model-error")

    monkeypatch.setattr(get_face_service(app.config), "load", unavailable)
    preload_face_model(app)
    warning = app.extensions["facelogin.startup_warnings"][0]
    assert warning["category"] == "model"
    assert warning["fatal"] is False
    assert "private-model-error" not in capsys.readouterr().err


def test_launcher_database_failure_does_not_bind(app, monkeypatch):
    import app as app_module
    import serve
    from services import health_service

    monkeypatch.setattr(app_module, "create_app", lambda *args: app)
    monkeypatch.setattr(health_service, "_database_ready", lambda app: False)
    monkeypatch.setattr(
        serve,
        "create_server",
        lambda *args, **kwargs: pytest.fail("Bound server before database check"),
    )
    with pytest.raises(StartupFailure, match="startup.database"):
        serve.main()


def test_launcher_invalid_grace_configuration(app, monkeypatch):
    import app as app_module
    import serve

    monkeypatch.setattr(app_module, "create_app", lambda *args: app)
    monkeypatch.setenv("SHUTDOWN_GRACE_SECONDS", "private-invalid-value")
    with pytest.raises(StartupFailure, match="startup.configuration"):
        serve.main()


def test_missing_launcher_dependency_is_classified_in_subprocess():
    import subprocess
    import sys
    from pathlib import Path

    script = """
import builtins
original_import = builtins.__import__
def guarded_import(name, *args, **kwargs):
    if name == 'waitress':
        raise ModuleNotFoundError('private-import-message')
    return original_import(name, *args, **kwargs)
builtins.__import__ = guarded_import
import serve
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert '"code":"startup.dependency"' in result.stderr
    assert "private-import-message" not in result.stderr
