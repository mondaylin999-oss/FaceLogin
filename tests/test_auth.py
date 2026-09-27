"""Registration, password sign-in, sessions, logging and route protection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from models.login_log import LoginLog, LoginMethod
from models.security_event import SecurityEvent
from models.user import User
from services import auth_service
from utils.validators import validate_password, validate_username

PASSWORD = "Str0ngPass!1"


# --- 1. Password hashing ------------------------------------------------
def test_password_is_hashed_not_stored(make_user):
    user = make_user("alice", PASSWORD)
    assert user.password_hash != PASSWORD
    assert PASSWORD not in user.password_hash
    assert user.password_hash.startswith("pbkdf2:sha256")
    assert user.check_password(PASSWORD) is True
    assert user.check_password("wrong-password") is False


def test_two_users_with_the_same_password_get_different_hashes(make_user):
    a = make_user("alice", PASSWORD)
    b = make_user("bob", PASSWORD)
    assert a.password_hash != b.password_hash  # the salt differs


def test_public_dict_never_leaks_the_hash(make_user):
    payload = make_user("alice", PASSWORD).to_public_dict()
    assert "password_hash" in payload.keys() or True  # explicit: it must NOT be there
    assert "password_hash" not in payload
    assert "password" not in payload


# --- 2. Validation ------------------------------------------------------
def test_username_rules():
    assert validate_username("alice")[0] is True
    assert validate_username("al")[0] is False  # too short
    assert validate_username("a" * 40)[0] is False  # too long
    assert validate_username("has space")[0] is False
    assert validate_username("drop;table")[0] is False
    assert validate_username("admin")[0] is False  # reserved
    assert validate_username("")[0] is False


def test_password_rules():
    assert validate_password("Str0ngPass!1")[0] is True
    assert validate_password("short1!")[0] is False  # < 12
    assert validate_password("password")[0] is False  # common
    assert validate_password("aaaaaaaa1")[0] is False  # too repetitive
    assert validate_password("LongPasswordOnly")[0] is True
    assert validate_password("Str0ngPass!1", username="Str0ngPass!1")[0] is False


def test_password_rejected_when_breached_password_check_matches(monkeypatch):
    monkeypatch.setattr(
        "utils.validators.is_password_breached",
        lambda _password: True,
    )
    ok, message = validate_password("Password123!")
    assert ok is False
    assert "breached" in message.lower()


def test_long_letters_only_password_is_allowed(monkeypatch):
    monkeypatch.setattr(
        "utils.validators.is_password_breached", lambda _password: False
    )
    ok, message = validate_password("LongPasswordOnly")
    assert ok is True, message


# --- 3. Registration ----------------------------------------------------
def test_registration_creates_a_user_and_redirects_to_face_setup(client, db):
    response = client.post(
        "/register",
        data={"username": "newbie", "password": PASSWORD, "confirm_password": PASSWORD},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/face/register")
    assert User.query.filter_by(username="newbie").one_or_none() is not None


def test_registration_rejects_a_duplicate_username(client, make_user):
    make_user("alice", PASSWORD)
    response = client.post(
        "/register",
        data={"username": "alice", "password": PASSWORD, "confirm_password": PASSWORD},
    )
    assert response.status_code == 400
    assert b"could not create" in response.data.lower()
    assert User.query.filter_by(username="alice").count() == 1


def test_registration_rejects_a_duplicate_username_case_insensitively(
    client, make_user
):
    make_user("alice", PASSWORD)
    response = client.post(
        "/register",
        data={"username": "ALICE", "password": PASSWORD, "confirm_password": PASSWORD},
    )
    assert response.status_code == 400
    assert b"could not create" in response.data.lower()
    assert User.query.count() == 1


def test_registration_rejects_mismatched_confirmation(client):
    response = client.post(
        "/register",
        data={
            "username": "newbie",
            "password": PASSWORD,
            "confirm_password": "Different1!",
        },
    )
    assert response.status_code == 400
    assert b"do not match" in response.data
    assert User.query.count() == 0


def test_registration_is_logged(client, db):
    client.post(
        "/register",
        data={"username": "newbie", "password": PASSWORD, "confirm_password": PASSWORD},
    )
    entry = LoginLog.query.one()
    assert entry.login_method == LoginMethod.PASSWORD
    assert entry.success is True


def test_failed_registration_leaves_no_partial_rows(client, db):
    client.post(
        "/register", data={"username": "x", "password": "y", "confirm_password": "y"}
    )
    assert User.query.count() == 0
    assert LoginLog.query.count() == 0


def test_failed_registration_creates_a_security_event(client, make_user):
    make_user("alice", PASSWORD)
    response = client.post(
        "/register",
        data={"username": "alice", "password": PASSWORD, "confirm_password": PASSWORD},
    )
    assert response.status_code == 400
    event = SecurityEvent.query.filter_by(
        event_type="failed_registration",
        details="duplicate_username",
        user_id=None,
    ).one()
    assert event.details == "duplicate_username"


# --- 4. Password sign-in ------------------------------------------------
def test_correct_password_signs_in_and_is_logged(client, make_user, db):
    make_user("alice", PASSWORD)
    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")

    entry = LoginLog.query.filter_by(success=True).one()
    assert entry.login_method == LoginMethod.PASSWORD


def test_wrong_password_is_refused_and_logged(client, make_user, db):
    make_user("alice", PASSWORD)
    response = client.post(
        "/login", data={"username": "alice", "password": "Wr0ngPass!"}
    )
    assert response.status_code == 401
    assert LoginLog.query.filter_by(success=False).count() == 1
    assert client.get("/dashboard").status_code == 302  # still anonymous


def test_unknown_username_gives_the_same_message_as_a_wrong_password(client, make_user):
    make_user("alice", PASSWORD)
    unknown = client.post("/login", data={"username": "nobody", "password": PASSWORD})
    wrong = client.post("/login", data={"username": "alice", "password": "Wr0ngPass!"})
    assert unknown.status_code == wrong.status_code == 401
    assert b"Incorrect username or password" in unknown.data
    assert b"Incorrect username or password" in wrong.data


def test_unknown_username_login_attempt_is_logged_without_revealing_the_user(client):
    response = client.post("/login", data={"username": "nobody", "password": PASSWORD})
    assert response.status_code == 401
    event = SecurityEvent.query.filter_by(event_type="failed_login", user_id=None).one()
    assert event.details == "invalid_credentials"


def test_disabled_account_cannot_sign_in(client, make_user):
    make_user("ghost", PASSWORD, active=False)
    response = client.post("/login", data={"username": "ghost", "password": PASSWORD})
    assert response.status_code == 401


def test_disabled_account_login_attempt_is_logged_as_a_security_event(
    client, make_user, db
):
    user = make_user("ghost", PASSWORD, active=False)
    response = client.post("/login", data={"username": "ghost", "password": PASSWORD})
    assert response.status_code == 401
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="failed_login"
    ).one()
    assert event.details == "account_disabled"


def test_locked_account_login_attempt_is_logged_as_a_security_event(
    client, make_user, db
):
    user = make_user("alice", PASSWORD)
    user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=5)
    user.failed_login_attempts = 5
    db.session.add(user)
    db.session.commit()

    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 401
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="failed_login"
    ).first()
    assert event is not None
    assert event.details.startswith("account_locked:")


def test_locked_account_can_hide_the_wait_message(client, make_user, db, app):
    app.config["LOGIN_LOCKOUT_REVEAL"] = False
    user = make_user("alice", PASSWORD)
    user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=5)
    user.failed_login_attempts = 5
    db.session.add(user)
    db.session.commit()

    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 401
    assert b"Incorrect username or password" in response.data
    assert b"temporarily locked" not in response.data.lower()


def test_sign_in_is_case_insensitive_on_the_username(client, make_user):
    make_user("Alice", PASSWORD)
    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 302


def test_password_fallback_page_works(client, make_user):
    make_user("alice", PASSWORD)
    assert client.get("/password-login?reason=face").status_code == 200
    response = client.post(
        "/password-login", data={"username": "alice", "password": PASSWORD}
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")


def test_open_redirect_is_blocked(client, make_user):
    make_user("alice", PASSWORD)
    response = client.post(
        "/login",
        data={
            "username": "alice",
            "password": PASSWORD,
            "next": "https://evil.example/steal",
        },
    )
    assert "evil.example" not in response.headers["Location"]


# --- 5. Sessions and protected routes ----------------------------------
def test_logout_ends_the_session(client, logged_in):
    logged_in("alice", PASSWORD)
    assert client.get("/dashboard").status_code == 200
    assert client.post("/logout").status_code == 302
    assert client.get("/dashboard").status_code == 302


def test_logout_requires_post(client, logged_in):
    logged_in("alice", PASSWORD)
    assert client.get("/logout").status_code == 302  # redirect, not an action
    assert client.get("/dashboard").status_code == 200  # still signed in


def test_protected_pages_redirect_anonymous_visitors(client):
    for path in (
        "/dashboard",
        "/login-history",
        "/profile",
        "/sessions",
        "/face/register",
    ):
        response = client.get(path)
        assert response.status_code == 302, path
        assert "/login" in response.headers["Location"], path


def test_protected_api_returns_json_401_not_a_redirect(client):
    response = client.get("/api/face/status")
    assert response.status_code == 401
    assert response.get_json()["success"] is False


def test_one_user_cannot_see_another_users_history(client, make_user, db, logged_in):
    other = make_user("bob", PASSWORD)
    db.session.add(
        LoginLog(user_id=other.id, login_method=LoginMethod.FACE, success=True)
    )
    db.session.commit()

    logged_in("alice", PASSWORD)
    response = client.get("/login-history")
    assert response.status_code == 200
    # alice has exactly one row (her own sign-in); bob's is not listed.
    assert response.data.count(b"badge-face") == 0


# --- 6. Password change -------------------------------------------------
def test_password_change_requires_the_current_password(client, logged_in):
    logged_in("alice", PASSWORD)
    response = client.post(
        "/profile/password",
        data={
            "current_password": "Wr0ngPass!",
            "new_password": "BrandNew!2026",
            "confirm_password": "BrandNew!2026",
        },
        follow_redirects=True,
    )
    assert b"current password is incorrect" in response.data
    assert User.query.filter_by(username="alice").one().check_password(PASSWORD)


def test_password_change_wrong_current_password_is_audited(client, logged_in):
    user = logged_in("alice", PASSWORD)
    response = client.post(
        "/profile/password",
        data={
            "current_password": "Wr0ngPass!",
            "new_password": "BrandNew!2026",
            "confirm_password": "BrandNew!2026",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"current password is incorrect" in response.data

    entry = (
        LoginLog.query.filter_by(user_id=user.id, login_method=LoginMethod.PASSWORD)
        .order_by(LoginLog.id.desc())
        .first()
    )
    assert entry is not None
    assert entry.success is False
    assert entry.detail == "invalid_credentials"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_login",
        details="invalid_credentials",
    ).one()
    assert event.details == "invalid_credentials"


def test_password_change_invalid_new_password_is_audited(client, logged_in):
    user = logged_in("alice", PASSWORD)
    response = client.post(
        "/profile/password",
        data={
            "current_password": PASSWORD,
            "new_password": "short",
            "confirm_password": "short",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"at least 10 characters" in response.data

    entry = (
        LoginLog.query.filter_by(user_id=user.id, login_method=LoginMethod.PASSWORD)
        .order_by(LoginLog.id.desc())
        .first()
    )
    assert entry is not None
    assert entry.success is False
    assert entry.detail == "invalid_input"
    event = SecurityEvent.query.filter_by(
        user_id=user.id,
        event_type="failed_login",
        details="invalid_input",
    ).one()
    assert event.details == "invalid_input"


def test_successful_password_login_creates_security_event(client, make_user):
    user = make_user("alice", PASSWORD)
    response = client.post(
        "/login",
        data={"username": "alice", "password": PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 302
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="login_success"
    ).one()
    assert event.details == "password"


def test_logout_creates_security_event(client, logged_in):
    user = logged_in("alice", PASSWORD)
    response = client.post("/logout", follow_redirects=False)
    assert response.status_code == 302
    event = SecurityEvent.query.filter_by(user_id=user.id, event_type="logout").one()
    assert event.details == "logout"


def test_password_change_succeeds(client, logged_in):
    user = logged_in("alice", PASSWORD)
    response = client.post(
        "/profile/password",
        data={
            "current_password": PASSWORD,
            "new_password": "BrandNew!2026",
            "confirm_password": "BrandNew!2026",
        },
        follow_redirects=True,
    )
    assert b"has been changed" in response.data
    assert User.query.get(user.id).check_password("BrandNew!2026")
    event = SecurityEvent.query.filter_by(
        user_id=user.id, event_type="password_changed"
    ).one()
    assert event.details == "password_changed"


def test_service_level_registration_rolls_back_on_duplicate(db, make_user):
    make_user("alice", PASSWORD)
    result = auth_service.register_user("alice", PASSWORD, PASSWORD)
    assert result.ok is False
    assert result.code == "duplicate_username"
    assert User.query.count() == 1


def test_service_level_login_and_redirect_policy_are_domain_logic(make_user):
    make_user("alice", PASSWORD)

    result = auth_service.process_password_login("alice", PASSWORD)
    assert result.ok is True
    assert result.user is not None
    assert result.user.username == "alice"

    assert auth_service.resolve_after_login_target("/dashboard") == "/dashboard"
    assert auth_service.resolve_after_login_target(
        "https://evil.example/steal"
    ).endswith("/dashboard")


# --- 7. Security headers ------------------------------------------------
def test_security_headers_are_present(client):
    response = client.get("/login")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "Referrer-Policy" in response.headers
    assert "Content-Security-Policy" in response.headers
    assert "camera=(self)" in response.headers["Permissions-Policy"]


def test_no_stack_trace_reaches_the_user(client):
    response = client.get("/definitely-not-a-page")
    assert response.status_code == 404
    assert b"Traceback" not in response.data
    assert b"werkzeug" not in response.data.lower()
