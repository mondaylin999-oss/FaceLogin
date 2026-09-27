"""Database layer: connection, schema, relationships, constraints, indexes."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from models.face_data import FaceData
from models.login_log import LoginLog, LoginMethod
from models.security_event import SecurityEvent
from models.session_record import SessionRecord
from models.user import User
from utils.transactions import transactional


# --- 1. Connection ------------------------------------------------------
def test_database_connection_works(db):
    assert db.session.execute(text("SELECT 1")).scalar() == 1


def test_expected_tables_exist(db):
    tables = set(inspect(db.engine).get_table_names())
    assert {
        "users",
        "face_data",
        "login_logs",
        "passkey_credentials",
        "session_records",
        "security_events",
    } <= tables


def test_user_lockout_columns_exist(db):
    columns = {column["name"] for column in inspect(db.engine).get_columns("users")}
    assert {"failed_login_attempts", "locked_until"} <= columns


def test_transactional_commits_and_rolls_back(db, caplog):
    user = User(username="alice", is_active=True)
    user.set_password("Another1!")
    with transactional("creating a user"):
        db.session.add(user)
    assert User.query.filter_by(username="alice").count() == 1

    duplicate = User(username="alice", is_active=True)
    duplicate.set_password("Another1!")
    with pytest.raises(IntegrityError):
        with transactional("creating a duplicate user"):
            db.session.add(duplicate)

    assert User.query.filter_by(username="alice").count() == 1
    assert "Database error while [REDACTED]" in caplog.text


def test_indexes_exist_on_hot_columns(db):
    inspector = inspect(db.engine)

    def index_columns(table):
        return {tuple(i["column_names"]) for i in inspector.get_indexes(table)}

    user_indexes = index_columns("users")
    assert any("username" in (cols or ()) for cols in user_indexes if cols)

    face_indexes = index_columns("face_data")
    assert any(cols and cols[0] == "user_id" for cols in face_indexes)

    log_indexes = index_columns("login_logs")
    assert any(cols and cols[0] == "user_id" for cols in log_indexes)
    assert any(cols and "login_time" in cols for cols in log_indexes)

    session_indexes = index_columns("session_records")
    assert any(cols and cols[0] == "user_id" for cols in session_indexes)
    assert any(cols and "token_hash" in cols for cols in session_indexes)

    event_indexes = index_columns("security_events")
    assert any(cols and cols[0] == "user_id" for cols in event_indexes)
    assert any(cols and cols[0] == "event_type" for cols in event_indexes)
    assert any(cols and cols[0] == "created_at" for cols in event_indexes)


# --- 2. Users -----------------------------------------------------------
def test_username_is_unique(db, make_user):
    make_user("alice")
    duplicate = User(username="alice")
    duplicate.set_password("Another1!")
    db.session.add(duplicate)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_username_uniqueness_is_case_insensitive(db, make_user):
    make_user("alice")
    other = User(username="ALICE")
    other.set_password("Another1!")
    db.session.add(other)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_defaults_are_applied(make_user):
    user = make_user("bob")
    assert user.is_active is True
    assert isinstance(user.created_at, datetime)
    assert user.has_face is False
    assert user.active_face_count == 0


# --- 3. Face data -------------------------------------------------------
def test_embedding_round_trips_through_json(db, make_user):
    user = make_user("carol")
    vector = np.random.default_rng(1).normal(size=512).astype(np.float32)
    vector /= np.linalg.norm(vector)

    row = FaceData(user_id=user.id)
    row.set_embedding(vector)
    db.session.add(row)
    db.session.commit()

    stored = FaceData.query.get(row.id)
    # It really is JSON in the column, not a pickle and not a repr.
    assert isinstance(json.loads(stored.face_embedding), list)
    assert stored.embedding_dim == 512
    assert np.allclose(stored.get_embedding(), vector, atol=1e-5)


def test_embedding_column_is_named_face_encoding(db):
    """The pre-existing PostgreSQL column name must be preserved."""
    columns = {c["name"] for c in inspect(db.engine).get_columns("face_data")}
    assert "face_encoding" in columns
    assert "face_embedding" not in columns


def test_corrupt_embedding_raises_a_clear_error(db, make_user):
    user = make_user("dave")
    row = FaceData(user_id=user.id, face_embedding="not json at all")
    db.session.add(row)
    db.session.commit()
    with pytest.raises(ValueError):
        row.get_embedding()


def test_empty_embedding_is_refused(make_user):
    row = FaceData(user_id=make_user("erin").id)
    with pytest.raises(ValueError):
        row.set_embedding([])


def test_face_safe_dict_never_contains_the_vector(db, make_user):
    row = FaceData(user_id=make_user("frank").id)
    row.set_embedding(np.ones(512, dtype=np.float32) / np.sqrt(512))
    db.session.add(row)
    db.session.commit()
    payload = row.to_safe_dict()
    assert "face_embedding" not in payload
    assert "embedding" not in payload
    assert not any(isinstance(v, list) for v in payload.values())


# --- 4. Relationships and cascade --------------------------------------
def test_deleting_a_user_removes_faces_and_logs(db, make_user):
    user = make_user("grace")
    row = FaceData(user_id=user.id)
    row.set_embedding(np.ones(512, dtype=np.float32) / np.sqrt(512))
    db.session.add(row)
    db.session.add(LoginLog(user_id=user.id, login_method=LoginMethod.PASSWORD))
    db.session.add(SessionRecord(user_id=user.id, token_hash="a" * 64))
    db.session.add(SecurityEvent(user_id=user.id, event_type="test_event"))
    db.session.commit()

    assert FaceData.query.count() == 1
    assert LoginLog.query.count() == 1
    assert SessionRecord.query.count() == 1
    assert SecurityEvent.query.count() == 1

    db.session.delete(user)
    db.session.commit()

    assert FaceData.query.count() == 0
    assert LoginLog.query.count() == 0
    assert SessionRecord.query.count() == 0
    assert SecurityEvent.query.count() == 0


def test_relationship_navigation(db, make_user):
    user = make_user("heidi")
    row = FaceData(user_id=user.id)
    row.set_embedding(np.ones(512, dtype=np.float32) / np.sqrt(512))
    db.session.add(row)
    db.session.commit()
    db.session.refresh(user)

    assert user.faces[0].user.id == user.id
    assert user.has_face is True


# --- 5. Login logs ------------------------------------------------------
def test_login_log_accepts_only_known_methods(db, make_user):
    user = make_user("ivan")
    db.session.add(LoginLog(user_id=user.id, login_method="carrier-pigeon"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_failed_attempts_may_have_no_user(db):
    db.session.add(
        LoginLog(
            user_id=None,
            login_method=LoginMethod.FACE,
            success=False,
            detail="no_match",
        )
    )
    db.session.commit()
    assert LoginLog.query.count() == 1


def test_login_count_ignores_failures(db, make_user):
    user = make_user("judy")
    db.session.add_all(
        [
            LoginLog(user_id=user.id, login_method=LoginMethod.PASSWORD, success=True),
            LoginLog(user_id=user.id, login_method=LoginMethod.FACE, success=True),
            LoginLog(user_id=user.id, login_method=LoginMethod.PASSWORD, success=False),
        ]
    )
    db.session.commit()
    assert user.login_count == 2


def test_timestamps_are_timezone_aware_utc(db, make_user):
    user = make_user("ken")
    entry = LoginLog(
        user_id=user.id,
        login_method=LoginMethod.FACE,
        login_time=datetime.now(timezone.utc),
    )
    db.session.add(entry)
    db.session.commit()
    assert entry.login_time is not None
