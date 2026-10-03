"""Execute the shipped SQL on isolated real PostgreSQL schemas, never public."""

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from extensions import db
from verify.postgres_testing import isolated_postgres_schema

pytestmark = pytest.mark.postgres
ROOT = Path(__file__).resolve().parents[1]

LEGACY = """
CREATE TABLE users (id SERIAL PRIMARY KEY, username VARCHAR(64) NOT NULL UNIQUE,
 password_hash VARCHAR(255) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
CREATE TABLE face_data (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 face_encoding TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
CREATE TABLE login_logs (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 login_time TIMESTAMPTZ NOT NULL DEFAULT NOW(), login_method VARCHAR(20) NOT NULL);
"""


def run_sql(engine, sql):
    connection = engine.raw_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh", "legacy-upgrade"])
def test_shipped_sql_is_repeatable_and_preserves_records(legacy):
    with isolated_postgres_schema(os.environ["TEST_POSTGRES_URL"]) as config:
        engine = create_engine(
            config["SQLALCHEMY_DATABASE_URI"], **config["SQLALCHEMY_ENGINE_OPTIONS"]
        )
        try:
            schema = (ROOT / "database/schema.sql").read_text()
            migration = (ROOT / "database/migrate_existing.sql").read_text()
            run_sql(engine, LEGACY if legacy else schema)
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO users (username,password_hash) VALUES ('migration-fixture','synthetic-not-a-login')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO face_data (user_id,face_encoding) VALUES (1,:embedding)"
                    ),
                    {"embedding": json.dumps([0.0] * 512)},
                )
                connection.execute(
                    text(
                        "INSERT INTO login_logs (user_id,login_method) VALUES (1,:method)"
                    ),
                    {"method": " PWD " if legacy else "password"},
                )
            for _ in range(2):
                run_sql(engine, migration)
                if not legacy:
                    run_sql(engine, schema)
            inspector = inspect(engine)
            for table in db.metadata.sorted_tables:
                actual = {
                    column["name"] for column in inspector.get_columns(table.name)
                }
                assert (
                    set(table.columns.keys()) <= actual
                ), f"Missing ORM columns: {table.name}"
            attendance_uniques = {
                item["name"]
                for item in inspector.get_unique_constraints("attendance_records")
            }
            assert "uq_attendance_lesson_student" in attendance_uniques
            attendance_foreign_keys = {
                item["name"]
                for item in inspector.get_foreign_keys("attendance_records")
            }
            assert {
                "fk_attendance_lesson_class",
                "fk_attendance_enrollment",
            } <= attendance_foreign_keys
            with engine.connect() as connection:
                assert connection.execute(
                    text("SELECT username,password_hash FROM users")
                ).one() == ("migration-fixture", "synthetic-not-a-login")
                assert (
                    json.loads(
                        connection.execute(
                            text("SELECT face_encoding FROM face_data")
                        ).scalar_one()
                    )
                    == [0.0] * 512
                )
                assert connection.execute(
                    text("SELECT login_method,success FROM login_logs")
                ).one() == ("password", True)
                assert connection.execute(
                    text("SELECT is_active,failed_login_attempts FROM users")
                ).one() == (True, 0)
                indexes = {item["name"] for item in inspector.get_indexes("users")}
                assert "ix_users_username_lower" in indexes
                checks = {
                    item["name"]
                    for item in inspector.get_check_constraints("login_logs")
                }
                assert "ck_login_logs_method" in checks
        finally:
            engine.dispose()
