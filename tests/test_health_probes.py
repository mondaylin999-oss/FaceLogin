import pytest
from sqlalchemy import text

from services import health_service


@pytest.mark.parametrize("path", ["/api/live", "/api/ready", "/api/health"])
def test_probe_success_is_generic_and_not_cached(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.get_json() == {
        "status": "alive" if path == "/api/live" else "ready"
    }
    assert response.headers["Cache-Control"] == "no-store"


def test_liveness_survives_missing_schema_and_signed_in_cookie(
    app, client, db, monkeypatch
):
    db.session.execute(text("DROP TABLE users"))
    db.session.commit()
    with client.session_transaction() as session:
        session["_user_id"] = "1"
        session["_fresh"] = True

    def forbidden(*args, **kwargs):
        pytest.fail("Liveness must not access dependencies or load a user")

    monkeypatch.setattr(app.login_manager, "_user_callback", forbidden)
    monkeypatch.setattr(health_service, "_database_ready", forbidden)
    monkeypatch.setattr(health_service, "_model_ready", forbidden)
    monkeypatch.setattr(health_service.tempfile, "TemporaryFile", forbidden)
    assert client.get("/api/live").get_json() == {"status": "alive"}


@pytest.mark.parametrize("path", ["/api/ready", "/api/health"])
def test_readiness_fails_on_missing_schema_even_with_auth_cookie(app, client, db, path):
    with client.session_transaction() as session:
        session["_user_id"] = "1"
    db.session.execute(text("DROP TABLE users"))
    db.session.commit()
    response = client.get(path)
    assert response.status_code == 503
    assert response.get_json() == {"status": "not_ready"}
    assert response.headers["Cache-Control"] == "no-store"


def test_required_model_checks_runtime_without_loading(
    app, client, monkeypatch, tmp_path
):
    from services.face_service import get_face_service

    service = get_face_service(app.config)

    def forbidden():
        pytest.fail("Readiness must not load/download models")

    monkeypatch.setattr(service, "load", forbidden)
    app.config.update(READINESS_REQUIRE_FACE_MODEL=True, INSIGHTFACE_ROOT=str(tmp_path))
    assert client.get("/api/ready").status_code == 503
    service._analysis = object()
    assert client.get("/api/ready").status_code == 200


def test_password_only_readiness_skips_model(app, client, monkeypatch):
    app.config["READINESS_REQUIRE_FACE_MODEL"] = False
    monkeypatch.setattr(
        health_service,
        "_model_ready",
        lambda app: pytest.fail("Optional model checked"),
    )
    assert client.get("/api/ready").status_code == 200


def test_image_storage_required_only_when_enabled(app, client, tmp_path, monkeypatch):
    app.config["UPLOAD_FOLDER"] = tmp_path
    app.config["STORE_FACE_IMAGES"] = True
    assert client.get("/api/ready").status_code == 200
    assert list(tmp_path.iterdir()) == []

    def unavailable(*args, **kwargs):
        raise OSError("private-filesystem-path")

    monkeypatch.setattr(health_service.tempfile, "TemporaryFile", unavailable)
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.get_json() == {"status": "not_ready"}
    app.config["STORE_FACE_IMAGES"] = False
    assert client.get("/api/ready").status_code == 200


def test_rate_limit_storage_is_required(strict_app, monkeypatch):
    from extensions import limiter

    client = strict_app.test_client()
    monkeypatch.setattr(limiter.storage, "check", lambda: False)
    assert client.get("/api/live").status_code == 200
    assert client.get("/api/ready").status_code == 503
    monkeypatch.setattr(limiter.storage, "check", lambda: True)
    assert client.get("/api/ready").status_code == 200


def test_backend_exceptions_do_not_expose_details_even_in_debug(
    app, client, monkeypatch
):
    app.debug = True

    def unavailable(app):
        raise RuntimeError("postgresql://private:password@database/internal")

    monkeypatch.setattr(health_service, "_database_ready", unavailable)
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.get_json() == {"status": "not_ready"}
    assert "postgresql" not in response.get_data(as_text=True)
