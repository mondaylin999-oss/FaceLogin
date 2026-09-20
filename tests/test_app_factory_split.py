from app_factory.factory import create_app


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
