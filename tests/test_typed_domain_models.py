from services.auth_service import AuthResult
from services.domain_models import ApiError, ApiSuccess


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
    success = ApiSuccess(message="Welcome back.", status=200, payload={"redirect": "/dashboard"})
    payload = success.to_dict()

    assert payload["success"] is True
    assert payload["redirect"] == "/dashboard"
