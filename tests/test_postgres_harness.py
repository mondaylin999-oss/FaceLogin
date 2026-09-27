"""Isolation safeguards must pass even on machines without PostgreSQL."""

from unittest.mock import Mock

import pytest

from verify import postgres_testing as harness


@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        "not-a-url",
        "sqlite:///:memory:",
        "postgresql://test:DO_NOT_ECHO@remote.example/facelogin_test",
        "postgresql://test:DO_NOT_ECHO@localhost/face_login",
        "postgresql://test:DO_NOT_ECHO@localhost/postgres",
        "postgresql://test:DO_NOT_ECHO@localhost/facelogin_test?options=-csearch_path=public",
        "postgresql://test:DO_NOT_ECHO@localhost/facelogin_test?host=remote.example",
        "postgresql://test:DO_NOT_ECHO@localhost:0/facelogin_test",
        "postgresql://test:DO_NOT_ECHO@localhost:99999/facelogin_test",
        "postgresql+pg8000://test@localhost/facelogin_test",
    ],
)
def test_test_url_rejects_unsafe_targets_without_echoing_credentials(url):
    with pytest.raises(ValueError) as raised:
        harness.validate_postgres_test_url(url)
    assert "DO_NOT_ECHO" not in str(raised.value)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_test_url_accepts_only_direct_local_test_database(host):
    url = harness.validate_postgres_test_url(
        f"postgresql+psycopg2://test@{host}:55432/facelogin_test"
    )
    assert url.database == "facelogin_test"


@pytest.mark.parametrize(
    "action,schema",
    [
        ("DROP", "public"),
        ("DROP", "facelogin_pytest_unsafe"),
        ("DROP", "facelogin_pytest_" + "a" * 32 + ";DROP SCHEMA public"),
        ("ALTER", "facelogin_pytest_" + "a" * 32),
    ],
)
def test_schema_ddl_refuses_unowned_or_injected_names(action, schema):
    with pytest.raises(ValueError, match="Refusing DDL"):
        harness.schema_statement(action, schema)


def test_schema_context_cleans_exact_schema_on_failure_and_disposes(monkeypatch):
    from unittest.mock import MagicMock

    owner, connection = MagicMock(), Mock()
    owner.begin.return_value.__enter__.return_value = connection
    connection.execute.return_value.scalar_one.return_value = "facelogin_test"
    monkeypatch.setattr(harness, "create_engine", lambda *args, **kwargs: owner)
    schema = None
    with pytest.raises(RuntimeError, match="synthetic"):
        with harness.isolated_postgres_schema(
            "postgresql://test@localhost/facelogin_test"
        ) as config:
            schema = config["POSTGRES_TEST_SCHEMA"]
            assert (
                config["SQLALCHEMY_ENGINE_OPTIONS"]["connect_args"]["options"]
                == f"-csearch_path={schema} -ctimezone=UTC"
            )
            raise RuntimeError("synthetic")
    statements = [str(call.args[0]) for call in connection.execute.call_args_list]
    assert statements == [
        "SELECT current_database()",
        f'CREATE SCHEMA "{schema}"',
        f'DROP SCHEMA "{schema}" CASCADE',
    ]
    owner.dispose.assert_called_once()


def test_schema_context_refuses_wrong_connected_database(monkeypatch):
    from unittest.mock import MagicMock

    owner = MagicMock()
    connection = owner.begin.return_value.__enter__.return_value
    connection.execute.return_value.scalar_one.return_value = "production"
    monkeypatch.setattr(harness, "create_engine", lambda *args, **kwargs: owner)
    with pytest.raises(ValueError, match="not the requested test database"):
        with harness.isolated_postgres_schema(
            "postgresql://test@localhost/facelogin_test"
        ):
            pytest.fail("unsafe database was accepted")
    assert [str(call.args[0]) for call in connection.execute.call_args_list] == [
        "SELECT current_database()"
    ]
    owner.dispose.assert_called_once()


def test_shared_fixture_ignores_legacy_test_database_url(request, monkeypatch):
    from config import TestingConfig

    monkeypatch.setattr(
        TestingConfig,
        "SQLALCHEMY_DATABASE_URI",
        "postgresql://test@remote.example/face_login",
    )
    app = request.getfixturevalue("app")
    with app.app_context():
        from extensions import db

        expected = "postgresql" if request.config.getoption("--postgres") else "sqlite"
        assert db.engine.dialect.name == expected
