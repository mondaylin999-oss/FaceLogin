from app_factory.factory import create_app


def test_create_app_builds_with_test_config():
    app = create_app("testing")

    assert app is not None
    assert app.config["TESTING"] is True
    assert app.name == "app"
    assert hasattr(app, "cli")
