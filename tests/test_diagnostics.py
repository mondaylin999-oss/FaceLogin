from pathlib import Path
from types import SimpleNamespace

import pytest

from services import diagnostics_service as diagnostics


def states(app):
    return {
        item["name"]: item["state"] for item in diagnostics.dependency_diagnostics(app)
    }


def test_anonymous_access_requires_login(client):
    assert client.get("/diagnostics").status_code == 302


def test_normal_accounts_denied_before_checks(app, client, logged_in, monkeypatch):
    logged_in()
    monkeypatch.setattr(
        diagnostics,
        "dependency_diagnostics",
        lambda app: pytest.fail("Unauthorized probes ran"),
    )
    assert client.get("/diagnostics").status_code == 403
    app.config["DIAGNOSTICS_USER_IDS"] = "99999,not-an-id"
    assert client.get("/diagnostics").status_code == 403


def test_allowed_account_gets_safe_page(app, client, logged_in, detector):
    user = logged_in()
    app.config["DIAGNOSTICS_USER_IDS"] = f" {user.id} "
    response = client.get("/diagnostics")
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"
    html = response.get_data(as_text=True)
    for label in (
        "Database connectivity",
        "Database schema",
        "Model files",
        "Model readiness",
        "Storage",
        "Migrations",
        "Configuration",
    ):
        assert label in html
    assert "Unknown" in html  # SQLite has no Supabase ledger.
    assert str(app.config["UPLOAD_FOLDER"]) not in html
    assert str(app.config["SQLALCHEMY_DATABASE_URI"]) not in html
    assert user.password_hash not in html


def test_probe_errors_are_isolated_and_not_exposed(app, monkeypatch):
    def unavailable(app):
        raise RuntimeError("postgresql://user:private-password@private-host/db")

    monkeypatch.setattr(diagnostics, "_database_connection", unavailable)
    result = diagnostics.dependency_diagnostics(app)
    assert result[0]["state"] == "failed"
    assert len(result) == 7
    assert "private-password" not in str(result)
    assert "private-host" not in str(result)


def test_model_checks_do_not_load_models(app, monkeypatch, tmp_path):
    from services.face_service import get_face_service

    service = get_face_service(app.config)
    monkeypatch.setattr(service, "load", lambda: pytest.fail("Unexpected model load"))
    app.config["INSIGHTFACE_ROOT"] = str(tmp_path)
    assert states(app)["Model files"] == "failed"
    pack = tmp_path / "models" / app.config["INSIGHTFACE_MODEL"]
    pack.mkdir(parents=True)
    (pack / "sample.onnx").write_bytes(b"file-presence-only")
    result = states(app)
    assert result["Model files"] == "passed"
    assert result["Model readiness"] == "failed"


def test_storage_probe_is_removed_and_bad_config_fails(app, tmp_path):
    app.config["UPLOAD_FOLDER"] = tmp_path
    assert states(app)["Storage"] == "passed"
    assert list(tmp_path.iterdir()) == []
    app.config["RATELIMIT_LOGIN"] = "invalid-private-setting"
    result = diagnostics.dependency_diagnostics(app)
    assert {row["name"]: row["state"] for row in result}["Configuration"] == "failed"
    assert "invalid-private-setting" not in str(result)


@pytest.mark.parametrize("applied_all", [True, False])
def test_supabase_migration_ledger_comparison(app, monkeypatch, applied_all):
    versions = {
        path.name.split("_", 1)[0]
        for path in (Path(app.root_path) / "supabase" / "migrations").glob("*.sql")
    }
    assert versions

    class Connection:
        dialect = SimpleNamespace(name="postgresql")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query):
            assert (
                str(query)
                == "SELECT version FROM supabase_migrations.schema_migrations"
            )
            return [(version,) for version in versions] if applied_all else []

    monkeypatch.setattr(
        diagnostics, "db", SimpleNamespace(engine=SimpleNamespace(connect=Connection))
    )
    monkeypatch.setattr(
        diagnostics,
        "inspect",
        lambda connection: SimpleNamespace(has_table=lambda *args, **kwargs: True),
    )
    assert diagnostics._migrations(app) is applied_all
