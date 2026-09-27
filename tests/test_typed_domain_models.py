from services.auth_service import AuthResult
from services.domain_models import ApiError, ApiSuccess
from services.exceptions import FaceRecognitionError


def test_auth_result_is_typed():
    result = AuthResult(ok=True, user=None, message="Signed in.", code="ok")
    assert result.ok is True
    assert result.message == "Signed in."


def test_api_error_is_typed_and_serializable():
    error = ApiError(message="Face not recognized.", code="no_match", status=401)
    payload = error.to_dict()

    assert payload["success"] is False
    assert payload["code"] == "no_match"
    assert payload["message"] == "Face not recognized."


def test_api_success_is_typed_and_serializable():
    success = ApiSuccess(
        message="Welcome back.", status=200, payload={"redirect": "/dashboard"}
    )
    payload = success.to_dict()

    assert payload["success"] is True
    assert payload["redirect"] == "/dashboard"


def test_structured_application_exceptions_expose_safe_metadata():
    exc = FaceRecognitionError(
        "camera_unavailable",
        "The camera stream could not be read.",
        http_status=400,
        remediation_hint="Try again in a moment.",
    )

    assert exc.code == "camera_unavailable"
    assert exc.safe_message == "The camera stream could not be read."
    assert exc.http_status == 400
    assert exc.remediation_hint == "Try again in a moment."
    assert exc.to_dict()["code"] == "camera_unavailable"
