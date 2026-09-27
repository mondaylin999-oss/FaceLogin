"""Sensitive material must not survive the centralized logging pipeline."""

import json
import logging
import sys

import pytest

from app_factory.log_redaction import REDACTED, SensitiveLogFilter, redact_value
from app_factory.logging_setup import JsonLogFormatter


def _format(message, args=(), **extra):
    record = logging.LogRecord(
        "facelogin.test", logging.INFO, __file__, 1, message, args, None
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(
        JsonLogFormatter(secret_key="test-secret", deployment="local").format(record)
    )


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ("password=ShortPass!", "ShortPass!"),
        ("password: 'ShortPass!'", "ShortPass!"),
        ('{"password":"ShortPass!"}', "ShortPass!"),
        ("Cookie: session=short-cookie; Path=/", "short-cookie"),
        ("Set-Cookie: auth=short-cookie; HttpOnly", "short-cookie"),
        ("Authorization: Bearer short-token", "short-token"),
        ("Bearer short-token", "short-token"),
        ("access_token=short-token", "short-token"),
        ("api_key=short-token", "short-token"),
        (
            "DATABASE_URL=postgresql://alice:short-password@db.example/app",
            "short-password",
        ),
        (
            "connection postgresql://alice:short-password@db.example/app",
            "short-password",
        ),
        (
            "image=data:image/png;base64,iVBORw0KGgoAAAABBBBCCCC",
            "iVBORw0KGgoAAAABBBBCCCC",
        ),
        ("embedding=[0.1, 0.2, 0.3, 0.4]", "0.1, 0.2"),
        ("face_encoding=[0.1, 0.2, 0.3, 0.4]", "0.1, 0.2"),
    ],
)
def test_sensitive_text_is_redacted(message, secret):
    payload = _format(message)
    assert secret not in json.dumps(payload)
    assert REDACTED in payload["message"]


def test_unlabelled_string_argument_is_redacted():
    payload = _format("Unexpected value %s", ("plain-short-password",))
    assert "plain-short-password" not in json.dumps(payload)
    assert payload["message"] == "Unexpected value [REDACTED]"


def test_binary_and_embedding_arguments_fail_closed():
    image = b"\xff\xd8\xff" + b"sensitive-image" * 50
    assert _format("Frame: %s", (image,))["message"] == REDACTED
    assert _format("Embedding: %s", ([0.1] * 512,))["message"] == REDACTED


def test_nested_structured_fields_are_redacted():
    value = {
        "headers": {"Authorization": "Bearer short-token", "Cookie": "session=abc"},
        "image": b"sensitive-image",
        "embedding": [0.1] * 512,
        "database_url": "postgresql://user:pass@host/db",
        "count": 3,
    }
    sanitized = redact_value(value)
    assert sanitized["headers"]["Authorization"] == REDACTED
    assert sanitized["headers"]["Cookie"] == REDACTED
    assert sanitized["image"] == REDACTED
    assert sanitized["embedding"] == REDACTED
    assert sanitized["database_url"] == REDACTED
    assert sanitized["count"] == 3


def test_extra_fields_and_exception_text_are_not_emitted():
    record = logging.LogRecord(
        "facelogin.test", logging.ERROR, __file__, 1, "Failed", (), None
    )
    record.headers = {"Authorization": "Bearer short-token"}
    record.image = b"sensitive-image"
    record.database_url = "postgresql://user:pass@host/db"
    record.audit_user_id = 42
    # Legitimate timestamps may contain the same digits as a numeric user ID.
    record.created = 42
    try:
        raise RuntimeError("password=private-value")
    except RuntimeError:
        record.exc_info = sys.exc_info()
    payload = json.loads(
        JsonLogFormatter(secret_key="test-secret", deployment="local").format(record)
    )
    assert payload["error_type"] == "RuntimeError"
    assert payload["user_identifier"].startswith("u_")
    assert payload["user_identifier"] != "42"
    assert "audit_user_id" not in payload
    assert "42" in payload["timestamp"]
    for secret in (
        "short-token",
        "sensitive-image",
        "user:pass",
        "private-value",
    ):
        assert secret not in json.dumps(payload)
    assert record.headers["Authorization"] == REDACTED
    assert record.image == REDACTED
    assert record.database_url == REDACTED
    assert record.exc_info is None


def test_filter_is_idempotent_across_multiple_handlers():
    record = logging.LogRecord(
        "facelogin.test",
        logging.INFO,
        __file__,
        1,
        "token=%s",
        ("private-value",),
        None,
    )
    redactor = SensitiveLogFilter("test-secret")
    assert redactor.filter(record)
    once = record.getMessage()
    assert redactor.filter(record)
    assert record.getMessage() == once
    assert "private-value" not in once
