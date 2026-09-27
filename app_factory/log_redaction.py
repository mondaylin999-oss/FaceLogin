"""Fail-closed redaction for application log records and JSON fields."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import traceback
from collections.abc import Mapping
from pathlib import Path

REDACTED = "[REDACTED]"
_MAX_TEXT_LENGTH = 4096
_SENSITIVE_KEY = re.compile(
    r"(?:user[_-]?id|password|passwd|passphrase|pwd|cookie|authorization|api[_-]?key|"
    r"token|secret|credential|private[_-]?key|database[_-]?(?:url|uri|dsn|password)|"
    r"db[_-]?(?:url|uri|dsn|password)|image|photo|frame|embedding|face[_-]?encoding|vector|"
    r"session[_-]?(?:id|token|cookie))",
    re.IGNORECASE,
)
_TEXT_PATTERNS = (
    re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=_-]+", re.IGNORECASE),
    re.compile(
        r"\b(?:postgres(?:ql)?|mysql(?:\+\w+)?|mariadb|mongodb(?:\+srv)?|"
        r"redis(?:s)?|sqlite)://[^\s\"'<>]+",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:authorization|proxy-authorization|cookie|set-cookie|x-api-key)\s*:\s*[^\r\n,}]+",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]{4,}={0,2}", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sb_secret_[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{20,})\b"
    ),
    re.compile(r"\b(?:/9j/|iVBORw0KGgo|UklGR|R0lGOD)[A-Za-z0-9+/=_-]{20,}"),
    re.compile(r"\b[A-Za-z0-9+/_-]{128,}={0,2}\b"),
    re.compile(r"\[(?:\s*-?\d+(?:\.\d+)?(?:e[+-]?\d+)?\s*,?){16,}\]", re.IGNORECASE),
)
_KEY_VALUE = re.compile(
    r"(?P<label>\b(?:user_id|password|passwd|passphrase|pwd|cookie|authorization|"
    r"api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|credential|"
    r"private[_-]?key|database[_-]?(?:url|uri|dsn|password)|db[_-]?(?:url|uri|dsn|password)|"
    r"image(?:[_-]?path|[_-]?data)?|photo|frame|embedding|face[_-]?encoding|vector|"
    r"session[_-]?(?:id|token|cookie))\b[\"']?\s*[:=]\s*)"
    r"(?P<value>\[[^\]]*\]|\"(?:\\.|[^\"])*\"|'(?:\\.|[^'])*'|[^\s,;}]+)",
    re.IGNORECASE | re.DOTALL,
)
_STANDARD_RECORD_FIELDS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
)
_SAFE_EXTRA_FIELDS = frozenset({"event", "method", "status_code", "error_type"})


def redact_text(value: str) -> str:
    """Strip recognizable secrets and refuse unusually large free-form payloads."""
    if len(value) > _MAX_TEXT_LENGTH:
        return REDACTED
    for pattern in _TEXT_PATTERNS:
        value = pattern.sub(REDACTED, value)
    return _KEY_VALUE.sub(lambda match: match.group("label") + REDACTED, value)


def redact_value(value, *, key: str | None = None, depth: int = 0):
    """Sanitize structured extras without calling arbitrary object repr methods."""
    if key is not None and _SENSITIVE_KEY.search(key):
        return REDACTED
    if depth > 4:
        return REDACTED
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return REDACTED
    if isinstance(value, Mapping):
        return {
            str(k): redact_value(v, key=str(k), depth=depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        if len(value) >= 8 and all(isinstance(item, (int, float)) for item in value):
            return REDACTED
        return [redact_value(item, depth=depth + 1) for item in value[:20]]
    return REDACTED


class SensitiveLogFilter(logging.Filter):
    """Sanitize a LogRecord once before any configured handler emits it."""

    _facelogin_redaction = True

    def __init__(self, secret_key: str) -> None:
        super().__init__()
        self._secret_key = str(secret_key).encode("utf-8")

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_facelogin_redacted", False):
            return True

        user_id = getattr(record, "audit_user_id", None)
        if user_id is not None:
            digest = hmac.new(
                self._secret_key, str(user_id).encode("utf-8"), hashlib.sha256
            ).hexdigest()
            record.safe_user_identifier = f"u_{digest[:16]}"
            record.audit_user_id = None

        if record.exc_info:
            record.error_type = getattr(
                record, "error_type", record.exc_info[0].__name__
            )
            record.safe_stack = (
                [
                    {
                        "file": Path(frame.filename).name,
                        "line": frame.lineno,
                        "function": frame.name,
                    }
                    for frame in traceback.extract_tb(record.exc_info[2])
                ]
                if record.exc_info[2]
                else []
            )
            record.exc_info = None
            record.exc_text = None
        record.stack_info = None

        arguments = (
            record.args.values() if isinstance(record.args, Mapping) else record.args
        )
        if not isinstance(record.msg, str) or any(
            not isinstance(argument, (str, bool, int, float)) for argument in arguments
        ):
            message = REDACTED
        else:
            try:
                message = record.getMessage()
            except (TypeError, ValueError):
                message = REDACTED
            for argument in arguments:
                if isinstance(argument, str) and argument:
                    message = message.replace(argument, REDACTED)
        record.msg = redact_text(message)
        record.args = ()
        record.message = record.msg

        for key, value in list(record.__dict__.items()):
            if key in _STANDARD_RECORD_FIELDS or key in {
                "msg",
                "args",
                "message",
                "safe_stack",
                "safe_user_identifier",
                "_facelogin_redacted",
                "audit_user_id",
            }:
                continue
            if key in _SAFE_EXTRA_FIELDS:
                record.__dict__[key] = redact_value(value, key=key)
            else:
                record.__dict__[key] = (
                    REDACTED if isinstance(value, str) else redact_value(value, key=key)
                )
        record._facelogin_redacted = True
        return True
