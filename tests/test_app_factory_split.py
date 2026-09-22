from pathlib import Path

import pytest
from sqlalchemy import text

from app_factory.configuration import validate_app_config
from app_factory.environment import detect_environment_capabilities
from app_factory.factory import create_app
from app_factory.features import resolve_feature_flags
from app_factory.runtime import resolve_runtime_context
from app_factory.version import get_app_version_metadata
from services.health_service import get_health_status


class DummyClock:
    def now(self):
        return "2024-01-01T00:00:00Z"


class DummyRandom:
    def choice(self, seq):
        return seq[0]


class DummyStorage:
    def save(self, *args, **kwargs):
        return "saved"


class DummyFaceService:
    def load(self):
        return "loaded"


class DummyDatabase:
    def session(self):
        return {"ok": True}


def test_create_app_builds_with_test_config():
    app = create_app("testing")

    assert app is not None
    assert app.config["TESTING"] is True
    assert app.name == "app"
    assert hasattr(app, "cli")


def test_create_app_accepts_dependency_injections():
    deps = {
        "face_recognition": DummyFaceService(),
        "database": DummyDatabase(),
        "clock": DummyClock(),
        "random": DummyRandom(),
        "storage": DummyStorage(),
    }

    app = create_app("testing", dependencies=deps)

    assert app.extensions["facelogin.dependencies"].face_recognition is deps["face_recognition"]
    assert app.extensions["facelogin.dependencies"].database is deps["database"]
    assert app.extensions["facelogin.dependencies"].clock is deps["clock"]
    assert app.extensions["facelogin.dependencies"].random is deps["random"]
    assert app.extensions["facelogin.dependencies"].storage is deps["storage"]


def test_validate_app_config_rejects_invalid_production_settings():
    app = create_app(
        "production",
        overrides={
            "SECRET_KEY": "very-secrets-long-enough",
            "SESSION_COOKIE_SECURE": True,
            "SQLALCHEMY_DATABASE_URI": "postgresql://postgres:postgres@localhost:5432/facelogin",
        },
    )
    app.config.update(
        SQLALCHEMY_DATABASE_URI="not-a-database-url",
        SESSION_COOKIE_SECURE=False,
        TRUSTED_PROXY_COUNT=-1,
        FACE_DISTANCE_THRESHOLD=2.5,
        FACE_MATCH_MARGIN=-0.1,
        RATELIMIT_LOGIN="bad rate value",
        INSIGHTFACE_ROOT="/this/path/does/not/exist",
    )

    with pytest.raises(ValueError, match="DATABASE_URL|SESSION_COOKIE_SECURE|TRUSTED_PROXY_COUNT|FACE_DISTANCE_THRESHOLD|RATELIMIT_LOGIN|INSIGHTFACE_ROOT"):
        validate_app_config(app)


def test_detect_environment_capabilities_reports_runtime_limits():
    capabilities = detect_environment_capabilities(
        env={
            "VERCEL": "1",
            "PYTEST_CURRENT_TEST": "pytest:test",
        },
        app_name="app",
    )

    assert capabilities.platform == "vercel"
    assert capabilities.is_serverless is True
    assert capabilities.is_testing is True
    assert capabilities.supports_persistent_filesystem is False
    assert capabilities.supports_file_writes is False
    assert capabilities.supports_temp_files is True
    assert capabilities.supports_network is True
    assert hasattr(capabilities, "to_dict")
    assert capabilities.to_dict()["platform"] == "vercel"

    app = create_app("testing")
    assert app.extensions["facelogin.environment"].platform == "local"


def test_resolve_feature_flags_respects_runtime_capabilities():
    flags = resolve_feature_flags(
        {
            "FEATURE_FACE_LOGIN_ENABLED": True,
            "FEATURE_FACE_ENROLLMENT_ENABLED": True,
            "FEATURE_PASSWORD_LOGIN_ENABLED": True,
            "FEATURE_LIVENESS_ENABLED": True,
            "FEATURE_IMAGE_RETENTION_ENABLED": True,
            "FEATURE_EXPERIMENTAL_ENABLED": True,
            "LIVENESS_ENABLED": True,
            "STORE_FACE_IMAGES": True,
        },
        capabilities={
            "platform": "vercel",
            "supports_persistent_filesystem": False,
            "supports_file_writes": False,
            "supports_temp_files": True,
        },
    )

    assert flags.face_login is True
    assert flags.face_enrollment is True
    assert flags.password_login is True
    assert flags.liveness is True
    assert flags.image_retention is False
    assert flags.experimental is False
    assert flags.to_dict()["image_retention"] is False
    assert flags.to_dict()["experimental"] is False


def test_get_health_status_reports_app_database_model_and_storage_readiness(app):
    health = get_health_status(app)

    assert health.app is True
    assert health.database is True
    assert health.model is True
    assert health.storage is True
    assert health.ok is True
    assert health.to_dict()["database"] is True

    app.config["INSIGHTFACE_ROOT"] = "/this/path/does/not/exist"
    failing = get_health_status(app)
    assert failing.model is False
    assert failing.ok is False


def test_get_app_version_metadata_reports_build_context():
    metadata = get_app_version_metadata(
        {
            "APP_VERSION": "1.2.3",
            "APP_GIT_COMMIT": "abc1234",
            "APP_BUILD_TIME": "2026-09-20T00:00:00Z",
            "APP_DEPLOYMENT_PLATFORM": "vercel",
        }
    )

    assert metadata.version == "1.2.3"
    assert metadata.git_commit == "abc1234"
    assert metadata.build_time == "2026-09-20T00:00:00Z"
    assert metadata.deployment_platform == "vercel"
    assert metadata.to_dict()["version"] == "1.2.3"

    app = create_app("testing")
    assert app.extensions["facelogin.version"].version.startswith("0.") or app.extensions["facelogin.version"].version


def test_resolve_runtime_context_unifies_environment_feature_and_version_data():
    runtime = resolve_runtime_context(
        {"APP_VERSION": "9.9.9", "FEATURE_EXPERIMENTAL_ENABLED": True},
        env={"VERCEL": "1", "PYTEST_CURRENT_TEST": "pytest:test"},
        app_name="app",
    )

    assert runtime.capabilities.platform == "vercel"
    assert runtime.feature_flags.experimental is False
    assert runtime.version.version == "9.9.9"
    assert runtime.to_dict()["platform"] == "vercel"

    app = create_app("testing")
    assert app.extensions["facelogin.runtime"].capabilities.platform == "local"


def test_architecture_doc_documents_backend_boundaries():
    doc = Path(__file__).resolve().parents[1] / "docs" / "architecture.md"
    text = doc.read_text(encoding="utf-8")

    for marker in (
        "HTTP boundary",
        "Service boundary",
        "Infrastructure boundary",
        "Routes are HTTP adapters",
        "Services do not import routes",
    ):
        assert marker in text


def test_health_route_exposes_runtime_readiness(app):
    client = app.test_client()

    response = client.get("/api/health")
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["ok"] is True
    assert payload["app"] is True
    assert "database" in payload
    assert "model" in payload
    assert "storage" in payload


def test_health_route_rejects_missing_required_table(app, db):
    client = app.test_client()
    db.session.execute(text("DROP TABLE security_events"))
    db.session.commit()

    response = client.get("/api/health")
    payload = response.get_json()

    assert response.status_code == 503
    assert payload["success"] is False
    assert payload["ok"] is False
    assert payload["database"] is False
    assert payload["code"] == "not_ready"
    assert "security_events" not in payload["message"]


def test_health_route_rejects_missing_required_column(app, db):
    db.session.execute(text("ALTER TABLE users DROP COLUMN locked_until"))
    db.session.commit()

    response = app.test_client().get("/api/health")
    payload = response.get_json()

    assert response.status_code == 503
    assert payload["database"] is False
    assert payload["success"] is False
