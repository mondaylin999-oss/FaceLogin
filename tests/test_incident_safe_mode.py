from types import SimpleNamespace

import pytest

from services.incident_service import incident_safe_mode


@pytest.mark.parametrize(
    "value,enabled",
    [(True, True), (False, False), ("true", True), ("false", False), ("1", True)],
)
def test_mode_boolean_parsing(value, enabled):
    assert incident_safe_mode({"INCIDENT_SAFE_MODE": value}) is enabled


@pytest.mark.parametrize("path", ["/api/face/login", "/api/face/login/challenge"])
def test_face_api_blocked_without_engine_use(app, client, monkeypatch, path):
    import routes.face as face

    app.config["INCIDENT_SAFE_MODE"] = True
    monkeypatch.setattr(
        face,
        "get_face_service",
        lambda *args: pytest.fail("Engine used during incident"),
    )
    response = client.post(
        path, json={"image": "private-image", "INCIDENT_SAFE_MODE": False}
    )
    assert response.status_code == 503
    assert response.get_json()["code"] == "face_login_disabled"
    assert response.headers["Cache-Control"] == "no-store"
    assert "private-image" not in response.get_data(as_text=True)


def test_disabled_page_has_no_camera_and_login_methods_remain(app, client):
    app.config["INCIDENT_SAFE_MODE"] = True
    response = client.get("/face/login")
    assert response.status_code == 503
    assert b"face_login.js" not in response.data
    html = client.get("/login").get_data(as_text=True)
    assert "Sign in with a passkey" in html
    assert "Sign in with password" in html
    assert "Sign in with face" not in html


def test_password_login_still_works(app, client, logged_in):
    app.config["INCIDENT_SAFE_MODE"] = True
    logged_in()
    assert client.get("/dashboard").status_code == 200


def test_passkey_challenge_still_available(app, client):
    app.config["INCIDENT_SAFE_MODE"] = True
    response = client.post("/api/passkey/login/options", json={})
    assert response.status_code == 200
    assert response.get_json()["options"]["challenge"]


def test_incident_readiness_does_not_require_model(app, client, monkeypatch):
    from services import health_service

    app.config.update(INCIDENT_SAFE_MODE=True, READINESS_REQUIRE_FACE_MODEL=True)
    monkeypatch.setattr(
        health_service,
        "_model_ready",
        lambda *args: pytest.fail("Required model in incident mode"),
    )
    assert client.get("/api/ready").status_code == 200


def test_incident_discards_existing_liveness_challenge(liveness_app, client):
    from services.liveness import challenge_store

    assert client.post("/api/face/login/challenge").status_code == 200
    with client.session_transaction() as session:
        token = session["face_login_challenge"]
    liveness_app.config["INCIDENT_SAFE_MODE"] = True
    assert client.post("/api/face/login").status_code == 503
    assert challenge_store.get(token) is None
    with client.session_transaction() as session:
        assert "face_login_challenge" not in session


def test_feature_flag_and_restoration(app, client):
    app.config["FEATURE_FACE_LOGIN_ENABLED"] = False
    assert client.post("/api/face/login/challenge").status_code == 503
    app.config["FEATURE_FACE_LOGIN_ENABLED"] = True
    app.config["INCIDENT_SAFE_MODE"] = False
    assert client.post("/api/face/login/challenge").status_code == 200


def test_mode_metadata_and_no_eager_load(monkeypatch, tmp_path):
    from app_factory import factory

    monkeypatch.setattr(
        factory,
        "preload_face_model",
        lambda app: pytest.fail("Eager load in incident mode"),
    )
    app = factory.create_app(
        "testing",
        overrides={
            "INCIDENT_SAFE_MODE": True,
            "FACE_EAGER_LOAD": True,
            "TESTING": False,
            "SECRET_KEY": "valid-long-test-secret-not-production",
            "LOG_DIR": tmp_path / "logs",
            "UPLOAD_FOLDER": tmp_path / "uploads",
        },
    )
    assert app.extensions["facelogin.features"].face_login is False
    assert app.extensions["facelogin.features"].password_login is True


def test_bad_model_root_does_not_block_incident_configuration(app):
    from app_factory.configuration import validate_app_config

    config = {
        **app.config,
        "TESTING": False,
        "INSIGHTFACE_ROOT": "/missing-private-model-root",
        "INCIDENT_SAFE_MODE": True,
    }
    validate_app_config(SimpleNamespace(config=config))
    config["INCIDENT_SAFE_MODE"] = False
    with pytest.raises(ValueError, match="INSIGHTFACE_ROOT"):
        validate_app_config(SimpleNamespace(config=config))


def test_passkey_completion_still_creates_authenticated_session(
    app, client, make_user, monkeypatch
):
    from services import passkey_service

    app.config["INCIDENT_SAFE_MODE"] = True
    user = make_user()
    client.post("/api/passkey/login/options", json={})
    monkeypatch.setattr(
        passkey_service,
        "authenticate",
        lambda *args, **kwargs: (user, SimpleNamespace(id=1)),
    )
    assert (
        client.post(
            "/api/passkey/login/complete", json={"credential": {"id": "test"}}
        ).status_code
        == 200
    )
    assert client.get("/dashboard").status_code == 200


def test_policy_rechecked_after_identification(
    app, client, detector, make_user, monkeypatch
):
    from services import identity_service
    from services.domain_models import MatchResult
    from tests.conftest import FakeFace, make_embedding, make_frame, centered_bbox

    user = make_user()
    detector.set_default([FakeFace(make_embedding(1), centered_bbox())])

    def identify(probes):
        app.config["INCIDENT_SAFE_MODE"] = True
        return MatchResult(True, user.id, 0.1, None, "matched")

    monkeypatch.setattr(identity_service, "identify", identify)
    response = client.post("/api/face/login", json={"image": make_frame()})
    assert response.status_code == 503
    with client.session_transaction() as session:
        assert "_user_id" not in session
