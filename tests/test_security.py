"""CSRF protection and brute-force rate limiting.

These run against the ``strict_app`` fixture, which is the only one with
``WTF_CSRF_ENABLED`` and ``RATELIMIT_ENABLED`` turned on.
"""

from __future__ import annotations

import re

from models.user import User

PASSWORD = "Str0ngPass!1"


def _csrf_token(client, path="/login"):
    """Scrape the token Flask-WTF put in the page."""
    html = client.get(path).data.decode("utf-8")
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token found in the form"
    return match.group(1)


def _make_user(app, username="alice", password=PASSWORD):
    from extensions import db

    user = User(username=username, is_active=True)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


# --- CSRF ---------------------------------------------------------------
def test_form_post_without_a_csrf_token_is_rejected(strict_app):
    client = strict_app.test_client()
    _make_user(strict_app)
    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 400
    assert b"session expired" in response.data.lower()


def test_form_post_with_a_valid_csrf_token_succeeds(strict_app):
    client = strict_app.test_client()
    _make_user(strict_app)
    token = _csrf_token(client)
    response = client.post(
        "/login", data={"username": "alice", "password": PASSWORD, "csrf_token": token}
    )
    assert response.status_code == 302


def test_ajax_post_without_the_csrf_header_is_rejected(strict_app):
    client = strict_app.test_client()
    response = client.post("/api/face/login/challenge", json={})
    assert response.status_code == 400
    assert response.get_json()["code"] == "csrf_error"


def test_ajax_post_with_the_csrf_header_is_accepted(strict_app):
    client = strict_app.test_client()
    token = _csrf_token(client)
    response = client.post(
        "/api/face/login/challenge", json={}, headers={"X-CSRFToken": token}
    )
    assert response.status_code == 200


def test_csrf_failures_do_not_leak_a_traceback(strict_app):
    client = strict_app.test_client()
    response = client.post("/login", data={"username": "a", "password": "b"})
    assert b"Traceback" not in response.data


# --- Rate limiting ------------------------------------------------------
def test_password_login_is_rate_limited(strict_app):
    client = strict_app.test_client()
    _make_user(strict_app)

    statuses = []
    for _ in range(6):
        token = _csrf_token(client)
        response = client.post(
            "/login",
            data={"username": "alice", "password": "Wr0ngPass!", "csrf_token": token},
        )
        statuses.append(response.status_code)

    assert 429 in statuses, f"expected a 429 among {statuses}"


def test_face_login_is_rate_limited(strict_app):
    client = strict_app.test_client()
    token = _csrf_token(client)

    statuses = []
    for _ in range(6):
        response = client.post(
            "/api/face/login/challenge", json={}, headers={"X-CSRFToken": token}
        )
        statuses.append(response.status_code)

    assert 429 in statuses, f"expected a 429 among {statuses}"


def test_rate_limited_api_answers_with_json(strict_app):
    client = strict_app.test_client()
    token = _csrf_token(client)
    last = None
    for _ in range(6):
        last = client.post(
            "/api/face/login/challenge", json={}, headers={"X-CSRFToken": token}
        )
    assert last.status_code == 429
    body = last.get_json()
    assert body["success"] is False
    assert body["code"] == "rate_limited"


def test_registration_is_rate_limited(strict_app):
    """Someone spraying the sign-up form is throttled after a few attempts.

    The submissions deliberately fail validation, which keeps the client
    anonymous so the /register page stays reachable for the next attempt.
    """
    client = strict_app.test_client()
    statuses = []
    for index in range(6):
        token = _csrf_token(client, "/register")
        response = client.post(
            "/register",
            data={
                "username": f"user{index}",
                "password": "weak",
                "confirm_password": "weak",
                "csrf_token": token,
            },
        )
        statuses.append(response.status_code)

    assert statuses[:3] == [400, 400, 400]
    assert statuses[3:] == [429, 429, 429]
    from models.user import User

    assert User.query.count() == 0


def test_account_lockout_triggers_after_repeated_failures(app, make_user):
    user = make_user("alice", PASSWORD)
    app.config.update(
        LOGIN_LOCKOUT_THRESHOLD=3,
        LOGIN_LOCKOUT_SECONDS=60,
        LOGIN_LOCKOUT_MAX_SECONDS=300,
    )

    from services import auth_service

    for _ in range(3):
        result = auth_service.authenticate_password("alice", "WrongPass!1")
        assert result.ok is False

    assert user.failed_login_attempts >= 3
    assert user.locked_until is not None

    locked = auth_service.authenticate_password("alice", PASSWORD)
    assert locked.ok is False
    assert locked.code in {"account_locked", "invalid_credentials"}
