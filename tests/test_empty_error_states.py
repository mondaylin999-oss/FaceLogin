"""Human recovery messages distinguish empty data from unavailable storage."""

import pytest
from sqlalchemy.exc import SQLAlchemyError

from extensions import db
from models.login_log import LoginLog
from services import login_service


def test_no_face_does_not_claim_password_only(client, logged_in):
    logged_in()
    profile = client.get("/profile").get_data(as_text=True)
    dashboard = client.get("/dashboard").get_data(as_text=True)
    assert "No face is enrolled" in profile
    assert "registered passkey" in profile and "enrolling a face is optional" in profile
    assert 'href="/face/register"' in profile
    assert "password only" not in profile + dashboard


def test_empty_history_has_action(client, logged_in):
    logged_in()
    LoginLog.query.delete()
    db.session.commit()
    page = client.get("/login-history").get_data(as_text=True)
    assert "No login history available" in page
    assert "retention policy" in page
    assert 'href="/dashboard"' in page
    dashboard = client.get("/dashboard").get_data(as_text=True)
    assert "No recent sign-in activity" in dashboard
    assert "This does not mean your account is new" in dashboard


def test_empty_pagination_is_not_empty_history(client, logged_in):
    logged_in()
    page = client.get("/login-history?page=999").get_data(as_text=True)
    assert "No activity on this page" in page
    assert "Go to first page" in page
    assert "No login history available" not in page


def test_database_page_is_not_empty_data(client, logged_in, monkeypatch):
    logged_in()

    def unavailable(*args, **kwargs):
        raise SQLAlchemyError("private-db-password-token")

    monkeypatch.setattr(login_service, "history_page", unavailable)
    response = client.get("/login-history")
    assert response.status_code == 503
    page = response.get_data(as_text=True)
    assert "database is unavailable" in page
    assert "site administrator" in page
    assert 'href="/login-history"' in page
    assert "Try loading this page again" in page
    assert "No login history available" not in page
    assert "private-db" not in page and "PostgreSQL is running" not in page


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_database_json_contract_stays_sanitized(app, client, method):
    @app.route("/api/test-database-state", methods=["GET", "POST"])
    def failure():
        raise SQLAlchemyError("private-db-password-token")

    response = client.open("/api/test-database-state", method=method)
    assert response.status_code == 503
    assert response.json["code"] == "database_unavailable"
    assert "private-db" not in response.get_data(as_text=True)


def test_database_post_page_has_no_resubmit_link(app, client):
    @app.post("/test-database-write")
    def failure():
        raise SQLAlchemyError("private-db-password-token")

    response = client.post("/test-database-write")
    assert response.status_code == 503
    page = response.get_data(as_text=True)
    assert "check your profile or history before submitting" in page
    assert "Try loading this page again" not in page
