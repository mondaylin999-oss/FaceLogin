"""
Shared pytest fixtures.

By default, shared application fixtures use SQLite in memory. ``--postgres``
switches those fixtures to isolated schemas on an explicitly configured local
test database. Face tests use a fake detector; neither mode needs a model or
webcam. Direct service tests also inject controlled dependency failures.
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import numpy as np
import pytest

# Make the application importable when pytest is run from anywhere.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app  # noqa: E402
from extensions import db as _db  # noqa: E402
from models.user import User  # noqa: E402
from services import face_index, face_service  # noqa: E402
from services.liveness import challenge_store  # noqa: E402
from verify.postgres_testing import (  # noqa: E402 - path setup must precede local imports
    isolated_postgres_schema,
    validate_postgres_test_url,
)


def pytest_addoption(parser):
    parser.addoption(
        "--postgres",
        action="store_true",
        help="Use TEST_POSTGRES_URL with per-test schema isolation",
    )
    parser.addoption(
        "--browser-e2e",
        action="store_true",
        help="Run opt-in local Chromium browser tests",
    )


def pytest_configure(config):
    # Also protect tests that build their own testing app rather than using the
    # shared fixture. Only database_config may select the PostgreSQL test URL.
    from config import TestingConfig

    TestingConfig.SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TestingConfig.SQLALCHEMY_ENGINE_OPTIONS = {}
    if config.getoption("--postgres"):
        try:
            validate_postgres_test_url(os.environ.get("TEST_POSTGRES_URL", ""))
        except ValueError as error:
            raise pytest.UsageError(str(error)) from None


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--browser-e2e"):
        for item in items:
            if "browser_e2e" in item.keywords:
                item.add_marker(
                    pytest.mark.skip(
                        reason="Browser tests require --browser-e2e and Chromium"
                    )
                )
    if not config.getoption("--postgres"):
        skip = pytest.mark.skip(
            reason="PostgreSQL integration requires --postgres and TEST_POSTGRES_URL"
        )
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(skip)


@pytest.fixture
def database_config(request):
    if not request.config.getoption("--postgres"):
        # Do not let a developer's TEST_DATABASE_URL redirect destructive
        # create/drop test fixtures to their normal database.
        yield {
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SQLALCHEMY_ENGINE_OPTIONS": {},
        }
        return
    with isolated_postgres_schema(os.environ["TEST_POSTGRES_URL"]) as overrides:
        yield overrides


# ---------------------------------------------------------------------- #
# Fake camera frames and fake detections                                 #
# ---------------------------------------------------------------------- #
class FakeFace:
    """Stands in for an ``insightface.app.common.Face``."""

    def __init__(self, embedding, bbox, det_score=0.95, yaw_ratio=0.0, pose_yaw=None):
        self.embedding = np.asarray(embedding, dtype=np.float32)
        norm = float(np.linalg.norm(self.embedding))
        self.normed_embedding = self.embedding / norm if norm else self.embedding
        self.bbox = np.asarray(bbox, dtype=np.float32)
        self.det_score = float(det_score)

        # Five keypoints: left eye, right eye, nose, left mouth, right mouth.
        # The nose is offset by yaw_ratio eye-widths, which is exactly what
        # FaceService._keypoint_yaw_ratio measures.
        x1, y1, x2, y2 = self.bbox
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        eye_span = (x2 - x1) * 0.35
        self.kps = np.asarray(
            [
                [cx - eye_span / 2, cy - (y2 - y1) * 0.12],
                [cx + eye_span / 2, cy - (y2 - y1) * 0.12],
                [cx + yaw_ratio * eye_span, cy],
                [cx - eye_span / 3, cy + (y2 - y1) * 0.22],
                [cx + eye_span / 3, cy + (y2 - y1) * 0.22],
            ],
            dtype=np.float32,
        )
        # [pitch, yaw, roll]; the sign is taken from kps, the magnitude here.
        if pose_yaw is not None:
            self.pose = np.asarray([0.0, float(pose_yaw), 0.0], dtype=np.float32)


def make_embedding(seed: int, dim: int = 512) -> np.ndarray:
    """A deterministic, L2-normalised pseudo-embedding."""
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=dim).astype(np.float32)
    return vector / float(np.linalg.norm(vector))


def nudge(vector: np.ndarray, amount: float, seed: int = 99) -> np.ndarray:
    """A slightly different vector -- 'the same face, a different frame'."""
    rng = np.random.default_rng(seed)
    noise = rng.normal(size=vector.shape).astype(np.float32)
    noise /= float(np.linalg.norm(noise))
    moved = vector + amount * noise
    return moved / float(np.linalg.norm(moved))


def make_frame(width: int = 640, height: int = 480) -> str:
    """A real JPEG data URL containing sharp noise (never a blank image)."""
    import cv2

    rng = np.random.default_rng(7)
    image = rng.integers(0, 255, size=(height, width, 3), dtype=np.uint8)
    ok, buffer = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    assert ok, "cv2 could not encode the test frame"
    return "data:image/jpeg;base64," + base64.b64encode(buffer.tobytes()).decode(
        "ascii"
    )


class FakeDetector:
    """Scriptable replacement for ``FaceService.detect``."""

    def __init__(self):
        self.queue: list[list[FakeFace]] = []
        self.default: list[FakeFace] = []
        self.calls = 0

    def set_default(self, faces):
        self.default = list(faces)

    def push(self, faces):
        """Answer the next call with *faces*, then fall back to the default."""
        self.queue.append(list(faces))

    def __call__(self, _image):
        self.calls += 1
        if self.queue:
            return self.queue.pop(0)
        return list(self.default)


def centered_bbox(width=640, height=480, ratio=0.45):
    """A face box covering *ratio* of the frame's shorter side."""
    size = min(width, height) * ratio
    cx, cy = width / 2, height / 2
    return [cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2]


# ---------------------------------------------------------------------- #
# Application fixtures                                                   #
# ---------------------------------------------------------------------- #
@pytest.fixture
def app(database_config):
    """A fresh app on SQLite or one isolated PostgreSQL test schema."""
    application = create_app("testing", overrides=database_config)
    application.config.update(
        WTF_CSRF_ENABLED=False,
        LIVENESS_ENABLED=False,
        MAX_FACE_SAMPLES=3,
        MIN_FACE_SAMPLES=2,
        FACE_DISTANCE_THRESHOLD=0.50,
        FACE_MATCH_MARGIN=0.05,
    )
    with application.app_context():
        try:
            _db.create_all()
            yield application
        finally:
            _db.session.remove()
            if _db.engine.dialect.name == "sqlite":
                _db.drop_all()
            _db.engine.dispose()
            face_index.reset_index()
            face_service.reset_face_service()
            challenge_store.clear()


@pytest.fixture
def liveness_app(app):
    """The same application, with the liveness challenges switched on."""
    app.config.update(LIVENESS_ENABLED=True, LIVENESS_CHALLENGE_COUNT=2)
    return app


@pytest.fixture
def strict_app(database_config):
    """An application with CSRF protection and rate limiting switched ON.

    Kept separate because every other test would otherwise have to carry a
    CSRF token, which tests Flask-WTF rather than FaceLogin.
    """
    # These flags are read by the extensions at init time, so they have to be
    # in place before create_app() wires them up.
    application = create_app(
        "testing",
        overrides={
            **database_config,
            "WTF_CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": True,
            "RATELIMIT_LOGIN": "3 per minute",
            "RATELIMIT_REGISTER": "3 per minute",
            "RATELIMIT_FACE_LOGIN": "3 per minute",
            "LIVENESS_ENABLED": False,
        },
    )
    from extensions import limiter

    limiter.reset()

    with application.app_context():
        try:
            _db.create_all()
            yield application
        finally:
            _db.session.remove()
            if _db.engine.dialect.name == "sqlite":
                _db.drop_all()
            _db.engine.dispose()
            limiter.reset()
            face_index.reset_index()
            face_service.reset_face_service()
            challenge_store.clear()


@pytest.fixture
def db(app):
    """The SQLAlchemy handle, inside the application context."""
    return _db


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def detector(app):
    """Install the fake detector into the process-wide FaceService."""
    face_service.reset_face_service()
    face_index.reset_index()
    service = face_service.get_face_service(app.config)
    fake = FakeDetector()
    service.detect = fake  # type: ignore[method-assign]
    service._analysis = object()  # pretend the model is loaded
    return fake


@pytest.fixture
def make_user(app):
    """Factory: ``make_user("alice")`` -> a committed User."""

    def _make(
        username: str = "alice", password: str = "Str0ngPass!1", active: bool = True
    ):
        user = User(username=username, is_active=active)
        user.set_password(password)
        _db.session.add(user)
        _db.session.commit()
        return user

    return _make


@pytest.fixture
def logged_in(client, make_user):
    """A signed-in client plus the user it belongs to."""

    def _login(username: str = "alice", password: str = "Str0ngPass!1"):
        user = make_user(username, password)
        response = client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=False,
        )
        assert response.status_code == 302, "fixture login failed"
        return user

    return _login


@pytest.fixture
def enrol(client, detector, app):
    """Factory: enrol *user* with *embedding* through the real HTTP API."""

    def _enrol(embedding, samples: int | None = None):
        count = samples or int(app.config["MAX_FACE_SAMPLES"])
        assert (
            client.post(
                "/api/face/register/start", json={"biometric_consent": True}
            ).status_code
            == 200
        )
        for i in range(count):
            detector.push(
                [FakeFace(nudge(embedding, 0.05, seed=100 + i), centered_bbox())]
            )
            response = client.post("/api/face/register", json={"image": make_frame()})
            assert response.status_code == 200, response.get_json()
        response = client.post("/api/face/register/complete")
        assert response.status_code == 200, response.get_json()
        return response.get_json()

    return _enrol
