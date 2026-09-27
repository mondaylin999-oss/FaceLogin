"""Local-only PostgreSQL test isolation; never falls back to DATABASE_URL."""

from contextlib import contextmanager
import re
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


def validate_postgres_test_url(raw):
    """Require a direct loopback connection to a specifically named test DB.

    Reject connection query parameters (including host/options overrides) and
    return errors that never echo credentials. Use a disposable server and role.
    """
    try:
        url = make_url(raw)
        valid = (
            url.drivername in {"postgresql", "postgresql+psycopg2"}
            and url.host in {"localhost", "127.0.0.1", "::1"}
            and url.database in {"facelogin_test", "facelogin_ci_test"}
            and not url.query
            and (url.port is None or 1 <= url.port <= 65535)
        )
    except (TypeError, ValueError, SQLAlchemyError):
        valid = False
    if not valid:
        raise ValueError(
            "TEST_POSTGRES_URL must use PostgreSQL on loopback, database "
            "facelogin_test or facelogin_ci_test, and no query parameters."
        ) from None
    return url


def schema_statement(action, schema):
    """Build DDL only for a generated test schema, never public or a user path."""
    if action not in {"CREATE", "DROP"} or not re.fullmatch(
        r"facelogin_pytest_[0-9a-f]{32}", schema
    ):
        raise ValueError("Refusing DDL outside a generated FaceLogin test schema.")
    suffix = " CASCADE" if action == "DROP" else ""
    return text(f'{action} SCHEMA "{schema}"{suffix}')


@contextmanager
def isolated_postgres_schema(raw_url):
    """Create one empty schema per test and remove only that exact schema.

    Application pools must be disposed before leaving this context. Its search
    path deliberately omits public so absent test tables cannot reach live ones.
    """
    url = validate_postgres_test_url(raw_url)
    schema = "facelogin_pytest_" + uuid.uuid4().hex
    owner = create_engine(url, connect_args={"connect_timeout": 5}, pool_pre_ping=True)
    created = False
    try:
        with owner.begin() as connection:
            if (
                connection.execute(text("SELECT current_database()")).scalar_one()
                != url.database
            ):
                raise ValueError(
                    "Connected database is not the requested test database."
                )
            connection.execute(schema_statement("CREATE", schema))
        created = True
        yield {
            "SQLALCHEMY_DATABASE_URI": url,
            "SQLALCHEMY_ENGINE_OPTIONS": {
                "pool_pre_ping": True,
                "connect_args": {
                    "connect_timeout": 5,
                    "options": f"-csearch_path={schema} -ctimezone=UTC",
                },
            },
            "POSTGRES_TEST_SCHEMA": schema,
        }
    finally:
        try:
            if created:
                with owner.begin() as connection:
                    connection.execute(schema_statement("DROP", schema))
        finally:
            owner.dispose()
