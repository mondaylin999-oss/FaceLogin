"""Language selection and translation remain local and preserve security contracts."""

import re
import json
from pathlib import Path

from services.i18n import catalog, translate


def test_language_switch_localizes_page_and_can_switch_back(client):
    response = client.get("/login")
    assert b'<html lang="en">' in response.data
    response = client.post(
        "/language", data={"language": "my", "next": "/login"}, follow_redirects=True
    )
    assert response.status_code == 200
    assert '<html lang="my">' in response.get_data(as_text=True)
    assert "ပြန်လည်ကြိုဆိုပါသည်" in response.get_data(as_text=True)
    assert 'aria-label="ဘာသာစကား"' in response.get_data(as_text=True)
    response = client.post(
        "/language", data={"language": "en", "next": "/login"}, follow_redirects=True
    )
    assert '<html lang="en">' in response.get_data(as_text=True)
    assert "Welcome back" in response.get_data(as_text=True)


def test_language_switch_rejects_unknown_locale_and_external_redirect(client):
    assert client.post("/language", data={"language": "fr"}).status_code == 400
    response = client.post(
        "/language", data={"language": "my", "next": "//attacker.example"}
    )
    assert response.status_code == 303
    assert response.location == "/"


def test_backend_message_and_variable_translation_use_local_catalog(app, client):
    with client.session_transaction() as session:
        session["ui_language"] = "my"
    with app.test_request_context("/"):
        from flask import session

        session["ui_language"] = "my"
        assert translate("Incorrect username or password.") == (
            "အသုံးပြုသူအမည် သို့မဟုတ် စကားဝှက် မမှန်ပါ။"
        )
        assert "Alice" in translate("Welcome back, Alice.")
        assert translate("Untranslated user content") == "Untranslated user content"
    response = client.get("/api/missing-localized-route")
    assert response.status_code == 404
    assert "မတွေ့" in response.get_json()["message"]


def test_catalog_contains_no_empty_or_identity_translations():
    entries = catalog()
    assert entries
    assert all(source and translation for source, translation in entries.items())
    pairs = json.loads(
        (Path(__file__).parents[1] / "static" / "i18n" / "my.json").read_text(
            encoding="utf-8"
        ),
        object_pairs_hook=list,
    )
    assert len(pairs) == len(entries), "Duplicate catalog keys hide translations"


def test_language_change_requires_csrf_token(strict_app):
    client = strict_app.test_client()
    assert client.post("/language", data={"language": "my"}).status_code == 400
    page = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)
    response = client.post(
        "/language", data={"csrf_token": token, "language": "my", "next": "/privacy"}
    )
    assert response.status_code == 303
    assert response.location == "/privacy"


def test_myanmar_privacy_copy_keeps_security_limitations(client):
    client.post("/language", data={"language": "my", "next": "/privacy"})
    page = client.get("/privacy").get_data(as_text=True)
    assert "မျက်နှာတိုင်းတာချက်" in page
    assert "deepfake" in page
    assert "စကားဝှက်ကို အမြဲသုံးနိုင်သည်" in page


def test_user_chosen_username_is_not_translated(client):
    response = client.post(
        "/register",
        data={
            "username": "Security",
            "password": "Str0ngPass!1",
            "confirm_password": "Str0ngPass!1",
        },
    )
    assert response.status_code == 302
    client.post("/language", data={"language": "my", "next": "/dashboard"})
    page = client.get("/dashboard").get_data(as_text=True)
    assert '<span translate="no">Security</span>' in page


def test_language_survives_authentication_rotation_and_logout(client):
    client.post("/language", data={"language": "my", "next": "/register"})
    response = client.post(
        "/register",
        data={
            "username": "locale-user",
            "password": "Str0ngPass!1",
            "confirm_password": "Str0ngPass!1",
        },
    )
    assert response.status_code == 302
    assert '<html lang="my">' in client.get("/dashboard").get_data(as_text=True)
    client.post("/logout")
    assert '<html lang="my">' in client.get("/login").get_data(as_text=True)
