"""Actual PostgreSQL semantics, not SQLite emulation or a mocked database."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DataError, IntegrityError

from models.face_data import FaceData
from models.login_log import LoginLog, LoginMethod
from models.passkey_credential import PasskeyCredential
from models.security_event import SecurityEvent
from models.session_record import SessionRecord
from models.user import User
from services.face_index import InMemoryEmbeddingIndex

pytestmark = pytest.mark.postgres


def test_real_postgres_and_schema_search_path(app, db):
    assert db.engine.dialect.name == "postgresql"
    assert (
        db.session.execute(text("SELECT version()"))
        .scalar_one()
        .startswith("PostgreSQL")
    )
    assert db.session.execute(text("SELECT current_database()")).scalar_one() in {
        "facelogin_test",
        "facelogin_ci_test",
    }
    assert (
        db.session.execute(text("SELECT current_schema()")).scalar_one()
        == app.config["POSTGRES_TEST_SCHEMA"]
    )
    assert (
        db.session.execute(text("SHOW search_path")).scalar_one()
        == app.config["POSTGRES_TEST_SCHEMA"]
    )
    assert User.query.count() == FaceData.query.count() == 0
    with db.engine.connect() as connection:
        assert (
            connection.execute(text("SELECT current_schema()")).scalar_one()
            == app.config["POSTGRES_TEST_SCHEMA"]
        )


def test_postgres_timestamptz_survives_database_reload(db, make_user):
    user = make_user()
    offset = timezone(timedelta(hours=6, minutes=30))
    instant = datetime(2026, 1, 1, 12, 30, tzinfo=offset)
    row = LoginLog(
        user_id=user.id, login_method=LoginMethod.PASSWORD, login_time=instant
    )
    db.session.add(row)
    db.session.commit()
    db.session.expire_all()
    assert row.login_time.tzinfo is not None
    assert row.login_time.utcoffset() == timedelta(0)
    assert row.login_time == instant.astimezone(timezone.utc)


def test_bytea_bigint_and_boolean_round_trip(db, make_user):
    user = make_user()
    user.webauthn_user_handle = bytes(range(32))
    row = PasskeyCredential(
        user_id=user.id,
        credential_id=b"\x00\xffsynthetic-id",
        public_key=b"\x00\xffpublic-key",
        sign_count=2**40,
        rp_id="localhost",
        name="Synthetic",
        backed_up=True,
    )
    db.session.add(row)
    db.session.commit()
    db.session.expire_all()
    assert bytes(user.webauthn_user_handle) == bytes(range(32))
    assert bytes(row.credential_id) == b"\x00\xffsynthetic-id"
    assert bytes(row.public_key) == b"\x00\xffpublic-key"
    assert row.sign_count == 2**40 and row.backed_up is True
    columns = {
        item["name"]: str(item["type"])
        for item in inspect(db.engine).get_columns("passkey_credentials")
    }
    assert columns["credential_id"] == "BYTEA" and columns["sign_count"] == "BIGINT"


@pytest.mark.parametrize(
    "table,values",
    [
        (
            "face_data",
            "user_id, face_encoding, embedding_dim, model_name, sample_index, is_active, created_at, updated_at",
        ),
        ("login_logs", "user_id, login_method, login_time, success"),
        (
            "passkey_credentials",
            "user_id, credential_id, public_key, rp_id, name, created_at",
        ),
        ("session_records", "user_id, token_hash, created_at, last_activity_at"),
        ("security_events", "user_id, event_type, created_at"),
    ],
)
def test_server_foreign_keys_reject_orphans(db, table, values):
    # Raw SQL bypasses ORM relationships, proving server-side FK enforcement.
    payloads = {
        "face_data": "999999, '[1,0]', 2, 'synthetic', 0, true, now(), now()",
        "login_logs": "999999, 'password', now(), true",
        "passkey_credentials": "999999, decode('0102','hex'), decode('0304','hex'), 'localhost', 'Synthetic', now()",
        "session_records": "999999, repeat('a',64), now(), now()",
        "security_events": "999999, 'synthetic', now()",
    }
    with pytest.raises(IntegrityError) as raised:
        db.session.execute(
            text(f"INSERT INTO {table} ({values}) VALUES ({payloads[table]})")
        )
        db.session.commit()
    assert raised.value.orig.pgcode == "23503"
    db.session.rollback()
    assert db.session.execute(text("SELECT 1")).scalar_one() == 1


def test_server_cascade_removes_all_owned_rows_but_not_anonymous_events(db, make_user):
    user = make_user()
    face = FaceData(user_id=user.id)
    face.set_embedding(np.array([1.0, 0.0, 0.0], dtype=np.float32))
    db.session.add_all(
        [
            face,
            LoginLog(user_id=user.id, login_method=LoginMethod.PASSWORD),
            PasskeyCredential(
                user_id=user.id,
                credential_id=b"synthetic",
                public_key=b"synthetic-public",
                rp_id="localhost",
            ),
            SessionRecord(user_id=user.id, token_hash="a" * 64),
            SecurityEvent(user_id=user.id, event_type="synthetic"),
            SecurityEvent(user_id=None, event_type="anonymous"),
            LoginLog(user_id=None, login_method=LoginMethod.FACE, success=False),
        ]
    )
    db.session.commit()
    user_id = user.id
    # A separate SQL connection avoids SQLAlchemy's own delete cascades.
    with db.engine.begin() as connection:
        connection.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
    db.session.expire_all()
    for model in (FaceData, PasskeyCredential, SessionRecord):
        assert model.query.count() == 0
    assert SecurityEvent.query.count() == LoginLog.query.count() == 1
    assert (
        SecurityEvent.query.one().user_id is None
        and LoginLog.query.one().user_id is None
    )


def test_server_varchar_limit_and_not_null_are_not_sqlite_behavior(db):
    with pytest.raises(DataError) as raised:
        db.session.execute(
            text(
                "INSERT INTO users(username,password_hash) VALUES (:name,'synthetic')"
            ),
            {"name": "a" * 65},
        )
    assert raised.value.orig.pgcode == "22001"
    db.session.rollback()
    with pytest.raises(IntegrityError) as raised:
        db.session.execute(
            text("INSERT INTO users(username,password_hash) VALUES ('synthetic',NULL)")
        )
    assert raised.value.orig.pgcode == "23502"
    db.session.rollback()
    assert User.query.count() == 0


def test_expression_index_enforces_case_insensitive_uniqueness(db, make_user):
    user = make_user("Alice")
    indexes = {item["name"]: item for item in inspect(db.engine).get_indexes("users")}
    assert indexes["ix_users_username_lower"]["unique"]
    with pytest.raises(IntegrityError) as raised:
        db.session.execute(
            text(
                "INSERT INTO users(username,password_hash,created_at,updated_at) VALUES ('ALICE','synthetic',now(),now())"
            )
        )
    assert raised.value.orig.pgcode == "23505"
    db.session.rollback()
    assert User.query.one().id == user.id


@pytest.mark.parametrize("kind", ["handle", "credential", "session"])
def test_binary_and_token_unique_constraints(db, make_user, kind):
    first, second = make_user(), make_user("other")
    if kind == "handle":
        first.webauthn_user_handle = b"synthetic-handle"
        db.session.commit()
        second.webauthn_user_handle = b"synthetic-handle"
    elif kind == "credential":

        def row(user):
            return PasskeyCredential(
                user_id=user.id,
                credential_id=b"synthetic-id",
                public_key=b"public",
                rp_id="localhost",
            )

        db.session.add(row(first))
        db.session.commit()
        db.session.add(row(second))
    else:
        db.session.add(SessionRecord(user_id=first.id, token_hash="a" * 64))
        db.session.commit()
        db.session.add(SessionRecord(user_id=second.id, token_hash="a" * 64))
    with pytest.raises(IntegrityError) as raised:
        db.session.commit()
    assert raised.value.orig.pgcode == "23505"
    db.session.rollback()
    assert User.query.count() == 2


def test_uncommitted_rows_are_invisible_and_rollback_recovers(db):
    db.session.execute(
        text(
            "INSERT INTO users(username,password_hash,created_at,updated_at) VALUES ('pending','synthetic',now(),now())"
        )
    )
    with db.engine.connect() as other:
        assert other.execute(text("SELECT count(*) FROM users")).scalar_one() == 0
    db.session.rollback()
    assert User.query.count() == 0
    db.session.execute(
        text(
            "INSERT INTO users(username,password_hash,created_at,updated_at) VALUES ('committed','synthetic',now(),now())"
        )
    )
    db.session.commit()
    with db.engine.connect() as other:
        assert other.execute(text("SELECT count(*) FROM users")).scalar_one() == 1


def test_face_index_detects_committed_changes_from_another_connection(db, make_user):
    user = make_user()
    index = InMemoryEmbeddingIndex()
    assert index.warm() == 0
    with db.engine.begin() as other:
        other.execute(
            text("""INSERT INTO face_data
            (user_id,face_encoding,embedding_dim,model_name,sample_index,is_active,created_at,updated_at)
            VALUES (:user,'[1,0,0]',3,'synthetic',0,true,now(),now())"""),
            {"user": user.id},
        )
    hits = index.search(np.array([1.0, 0.0, 0.0]))
    assert len(hits) == 1 and hits[0].user_id == user.id
    with db.engine.begin() as other:
        other.execute(
            text(
                "UPDATE face_data SET is_active=false,updated_at=now() WHERE user_id=:user"
            ),
            {"user": user.id},
        )
    assert index.search(np.array([1.0, 0.0, 0.0])) == []


def test_generated_schema_cleanup_preserves_peer_schema(app, db):
    from sqlalchemy import create_engine
    from verify.postgres_testing import isolated_postgres_schema

    url = app.config["SQLALCHEMY_DATABASE_URI"]
    parent_schema = app.config["POSTGRES_TEST_SCHEMA"]
    with isolated_postgres_schema(url) as config:
        child_schema = config["POSTGRES_TEST_SCHEMA"]
        engine = create_engine(
            config["SQLALCHEMY_DATABASE_URI"], **config["SQLALCHEMY_ENGINE_OPTIONS"]
        )
        try:
            with engine.begin() as connection:
                connection.execute(text("CREATE TABLE sentinel (id integer)"))
                assert (
                    connection.execute(text("SELECT current_schema()")).scalar_one()
                    == child_schema
                )
        finally:
            engine.dispose()
    assert (
        db.session.execute(
            text("SELECT to_regnamespace(:schema)"), {"schema": child_schema}
        ).scalar_one()
        is None
    )
    assert (
        db.session.execute(
            text("SELECT to_regnamespace(:schema)"), {"schema": parent_schema}
        ).scalar_one()
        == parent_schema
    )
    assert User.query.count() == 0
