"""JSON logging preserves correlation without exposing raw account identifiers."""

import json
import logging
import sys

from app_factory.logging_setup import JsonLogFormatter, ensure_request_log_context


def test_json_formatter_has_safe_request_context(app):
    formatter = JsonLogFormatter(secret_key=app.secret_key, deployment="render")
    with app.test_request_context("/login?token=private-value"):
        from flask import session

        session["_user_id"] = "12345"
        ensure_request_log_context()
        record = logging.LogRecord(
            "facelogin.test",
            logging.INFO,
            __file__,
            1,
            "Authentication succeeded: user_id=%s token=%s",
            (12345, "private-value"),
            None,
        )
        record.event = "authentication.attempt"
        payload = json.loads(formatter.format(record))

    assert payload["timestamp"].endswith("Z")
    assert payload["level"] == "INFO"
    assert payload["event"] == "authentication.attempt"
    assert len(payload["request_id"]) == 32
    assert payload["route"] == "/login"
    assert payload["latency_ms"] >= 0
    assert payload["deployment"] == "render"
    assert payload["user_identifier"].startswith("u_")
    assert "12345" not in json.dumps(payload)
    assert "private-value" not in json.dumps(payload)


def test_request_log_matches_response_id_and_uses_route_template(app):
    entries = []

    class CollectingHandler(logging.Handler):
        def emit(self, record):
            entries.append(json.loads(self.format(record)))

    handler = CollectingHandler()
    handler.setFormatter(
        JsonLogFormatter(secret_key=app.secret_key, deployment="local")
    )
    http_logger = logging.getLogger("facelogin.http")
    http_logger.addHandler(handler)
    try:
        response = app.test_client().get(
            "/api/health?token=private-value", headers={"X-Request-ID": "untrusted"}
        )
    finally:
        http_logger.removeHandler(handler)

    access = [entry for entry in entries if entry["event"] == "http.request.completed"]
    assert len(access) == 1
    assert access[0]["request_id"] == response.headers["X-Request-ID"]
    assert access[0]["request_id"] != "untrusted"
    assert access[0]["route"] == "/api/health"
    assert access[0]["method"] == "GET"
    assert access[0]["status_code"] == response.status_code
    assert access[0]["latency_ms"] >= 0
    assert "private-value" not in json.dumps(access[0])


def test_early_csrf_rejection_keeps_request_id(strict_app):
    response = strict_app.test_client().post("/login", data={"username": "alice"})
    assert response.status_code == 400
    assert len(response.headers["X-Request-ID"]) == 32


def test_exception_log_keeps_frame_metadata_without_exception_value():
    formatter = JsonLogFormatter(secret_key="test-secret", deployment="local")
    try:
        raise ValueError("password=private-value")
    except ValueError:
        record = logging.LogRecord(
            "facelogin.test",
            logging.ERROR,
            __file__,
            1,
            "Request failed",
            (),
            sys.exc_info(),
        )
    payload = json.loads(formatter.format(record))
    assert payload["error_type"] == "ValueError"
    assert (
        payload["stack"][-1]["function"]
        == "test_exception_log_keeps_frame_metadata_without_exception_value"
    )
    assert "private-value" not in json.dumps(payload)
