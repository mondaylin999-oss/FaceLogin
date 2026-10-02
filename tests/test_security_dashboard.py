"""Account isolation, privacy and accurate security overview states."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json

from flask import template_rendered
import pytest

from models.face_data import FaceData
from models.login_log import LoginLog
from models.passkey_credential import PasskeyCredential
from models.session_record import SessionRecord
from services import passkey_service
from tests.conftest import make_embedding


@contextmanager
def rendered(app):
    contexts = []

    def record(sender, template, context, **extra):
        if template.name == "security.html":
            contexts.append(context)

    template_rendered.connect(record, app)
    try:
        yield contexts
    finally:
        template_rendered.disconnect(record, app)


def test_security_requires_login(client):
    response = client.get("/security")
    assert response.status_code == 302
    assert "/login?" in response.location


def test_core_pages_keep_face_actions_without_repeated_secondary_controls(
    client, logged_in
):
    logged_in()
    dashboard = client.get("/dashboard").get_data(as_text=True)
    profile = client.get("/profile").get_data(as_text=True)

    assert 'href="/face/register"' in dashboard
    assert dashboard.count('href="/security"') == 1
    assert dashboard.count('action="/logout"') == 1
    assert profile.count('href="/sessions"') == 1


def test_security_data_is_owned_bounded_and_private(
    app, client, logged_in, make_user, db
):
    alice = logged_in()
    bob = make_user("other-account")
    now = datetime.now(timezone.utc)
    for user_id in (alice.id, bob.id, None):
        for index in range(7):
            db.session.add(
                LoginLog(
                    user_id=user_id,
                    login_method="password",
                    success=False,
                    login_time=now,
                    ip_address="203.0.113.123",
                    user_agent="private-raw-browser",
                    detail="private-login-detail",
                )
            )
    for index in range(7):
        db.session.add(LoginLog(user_id=alice.id, login_method="passkey", success=True))
    db.session.add(
        LoginLog(
            user_id=alice.id,
            login_method="face",
            success=False,
            login_time=now - timedelta(days=8),
        )
    )
    for index in range(8):
        db.session.add(
            SessionRecord(
                user_id=alice.id,
                token_hash=f"{index + 10:064x}",
                ip_address="203.0.113.123",
                user_agent="private-raw-browser",
            )
        )
    for user_id, revoked, when in (
        (bob.id, False, now),
        (alice.id, True, now),
        (alice.id, False, now - timedelta(days=8)),
    ):
        db.session.add(
            SessionRecord(
                user_id=user_id,
                token_hash=f"{user_id}-{revoked}-{when}",
                is_revoked=revoked,
                created_at=when,
                last_activity_at=when,
            )
        )
    db.session.commit()
    hashes = [item.token_hash for item in SessionRecord.query.all()]
    with rendered(app) as contexts:
        response = client.get("/security?user_id=" + str(bob.id))
    assert response.status_code == 200
    context = contexts[0]
    assert context["failure_count"] == 7
    assert len(context["recent_failures"]) == len(context["recent_logins"]) == 5
    assert all(item.user_id == alice.id for item in context["recent_failures"])
    assert all(item.user_id == alice.id for item in context["recent_logins"])
    assert context["session_count"] == 9
    assert len(context["security_sessions"]) == 5
    assert context["security_sessions"][0]["is_current"]
    assert context["security_sessions"][0]["last_activity_at"].endswith("+00:00")
    page = response.get_data(as_text=True)
    for private in (
        "other-account",
        "203.0.113.123",
        "private-raw-browser",
        "private-login-detail",
        *hashes,
    ):
        assert private not in page
    assert "203.0.113.0/24" in page
    assert "Failures alone do not prove" in page
    assert response.headers["Cache-Control"] == "no-store, max-age=0"
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"


def test_empty_records_do_not_claim_account_is_safe(client, logged_in, db):
    logged_in()
    LoginLog.query.delete()
    db.session.commit()
    page = client.get("/security").get_data(as_text=True)
    assert "No recorded failures in the last 7 days" in page
    assert "No successful sign-in records available" in page
    assert "not a security score or proof" in page
    assert "Unattributed anonymous attempts are not included" in page
    assert "Add a passkey" in page


@pytest.mark.parametrize("allowed", [True, False])
def test_enrolled_face_respects_incident_policy(app, client, logged_in, db, allowed):
    user = logged_in()
    db.session.add(
        FaceData(user_id=user.id, face_embedding=json.dumps(make_embedding(1).tolist()))
    )
    db.session.commit()
    app.config["INCIDENT_SAFE_MODE"] = not allowed
    page = client.get("/security").get_data(as_text=True)
    expected = (
        "service availability is not checked here"
        if allowed
        else "Temporarily disabled by the site"
    )
    assert expected in page
    assert "Not enrolled" not in page


@pytest.mark.parametrize("available", [True, False])
def test_passkey_registration_and_server_availability(
    client, logged_in, db, monkeypatch, available
):
    user = logged_in()
    db.session.add(
        PasskeyCredential(
            user_id=user.id,
            credential_id=b"synthetic-credential",
            public_key=b"synthetic-public-key",
            rp_id="localhost",
            name="private-credential-name",
        )
    )
    db.session.commit()
    if not available:
        monkeypatch.setattr(passkey_service, "generate_authentication_options", None)
    page = client.get("/security").get_data(as_text=True)
    assert (
        "Registered · 1 credential" if available else "Unavailable on this server"
    ) in page
    assert "Add a passkey" not in page
    assert "private-credential-name" not in page
    assert "synthetic-credential" not in page and "synthetic-public-key" not in page


def test_read_only_security_get_does_not_revoke_sessions(client, logged_in, db):
    logged_in()
    records = [
        (item.id, item.is_revoked, item.token_hash)
        for item in SessionRecord.query.all()
    ]
    client.get("/security")
    assert [
        (item.id, item.is_revoked, item.token_hash)
        for item in SessionRecord.query.all()
    ] == records
