"""Uniform JSON envelopes for the AJAX API.

Every ``/api/...`` endpoint answers with exactly one of these shapes:

.. code-block:: json

    { "success": true,  "message": "Face recognized", "redirect": "/dashboard" }
    { "success": false, "message": "Face not recognized", "code": "no_match" }

The browser never receives an embedding, a hash, a stack trace or a database
identifier it does not need.
"""

from __future__ import annotations

from typing import Any, Tuple

from flask.wrappers import Response

from services.domain_models import ApiError, ApiSuccess


def ok(message: str = "", *, status: int = 200, **payload: Any) -> Tuple[Response, int]:
    """A successful JSON response."""
    return ApiSuccess(message=message, status=status, payload=payload).as_response()


def fail(
    message: str, *, status: int = 400, code: str | None = None, **payload: Any
) -> Tuple[Response, int]:
    """A failed JSON response.

    *code* is a short machine-readable slug (``no_face``, ``multiple_faces``,
    ``no_match``...) that the JavaScript uses to decide what to show next.  It
    is deliberately coarse: it never distinguishes "this user does not exist"
    from "this password is wrong".
    """
    return ApiError(
        message=message, code=code, status=status, payload=payload
    ).as_response()
