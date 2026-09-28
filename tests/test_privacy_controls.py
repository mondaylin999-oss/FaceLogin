"""Consent and account-scoped, metadata-only privacy export."""

from models.face_data import FaceData
from models.security_event import SecurityEvent
from tests.conftest import make_embedding

PASSWORD = "Str0ngPass!1"


def test_enrollment_requires_explicit_boolean_consent(client, logged_in):
    logged_in()
    for body in (None, {}, {"biometric_consent": "true"}, {"biometric_consent": False}):
        response = client.post("/api/face/register/start", json=body)
        assert response.status_code == 400
        assert response.get_json()["code"] == "consent_required"
    assert client.post("/api/face/reregister").status_code == 400
    assert (
        client.post(
            "/api/face/register/start", json={"biometric_consent": True}
        ).status_code
        == 200
    )
    client.post("/api/face/register/cancel")
    assert (
        client.post("/api/face/register/complete").get_json()["code"]
        == "consent_required"
    )


def test_privacy_page_consent_retention_and_export(client, logged_in, enrol):
    user = logged_in("alice")
    public = client.get("/privacy")
    assert public.status_code == 200
    assert public.headers["Cache-Control"].startswith("no-store")
    assert b"Your privacy controls" in public.data

    enrol(make_embedding(10))
    assert (
        SecurityEvent.query.filter_by(
            user_id=user.id, event_type="face_enrolled", details="explicit_consent_v1"
        ).count()
        == 1
    )
    page = client.get("/privacy")
    assert b"Recorded when you last enrolled" in page.data
    assert b"3 active sample(s)" in page.data
    assert b"installation-wide operator setting" in page.data

    assert client.post("/privacy/export", data={"password": "wrong"}).status_code == 302
    response = client.post("/privacy/export", data={"password": PASSWORD})
    assert response.status_code == 200
    assert response.headers["Cache-Control"].startswith("no-store")
    assert "attachment" in response.headers["Content-Disposition"]
    payload = response.get_json()
    assert payload["account"]["username"] == "alice"
    assert len(payload["face_samples"]) == 3
    assert payload["retention"]["face_crops_stored"] is False
    assert payload["login_history"]
    assert "password_hash" not in response.text
    assert "face_encoding" not in response.text
    assert "face_embedding" not in response.text
    assert all(row.face_embedding not in response.text for row in FaceData.query.all())
    assert all("image_path" not in sample for sample in payload["face_samples"])
    assert FaceData.query.filter_by(user_id=user.id).count() == 3
    assert (
        client.post("/api/face/delete", json={"password": PASSWORD}).status_code == 200
    )
    assert (
        client.post("/api/face/register/complete").get_json()["code"]
        == "consent_required"
    )
    assert (
        b"No active face profile or current consent record"
        in client.get("/privacy").data
    )
    assert (
        client.post("/privacy/export", data={"password": PASSWORD}).get_json()[
            "face_consent_recorded_at"
        ]
        is None
    )


def test_export_is_account_scoped_and_requires_login(client, make_user):
    assert (
        client.post("/privacy/export", data={"password": PASSWORD}).status_code == 302
    )
    make_user("alice", PASSWORD)
    make_user("bob", PASSWORD)
    client.post("/login", data={"username": "alice", "password": PASSWORD})
    response = client.post("/privacy/export", data={"password": PASSWORD})
    assert response.status_code == 200
    assert response.get_json()["account"]["username"] == "alice"
    assert "bob" not in response.text
