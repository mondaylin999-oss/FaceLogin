import pytest

from services import identity_service, liveness
from services.domain_models import MatchResult
from services.face_service import FaceError, get_face_service
from services.metrics import (
    ApplicationMetrics,
    measure_face_processing,
    record_face_failure,
)
from tests.conftest import FakeFace, centered_bbox, make_embedding, make_frame


def metrics_text(app):
    return app.extensions["facelogin.metrics"].render(False)


@pytest.mark.parametrize(
    "code",
    [
        "bad_image",
        "no_face",
        "multiple_faces",
        "low_confidence",
        "too_far",
        "too_close",
        "blurry",
    ],
)
def test_quality_failures_count_once(app, client, monkeypatch, code):
    def reject(payload):
        raise FaceError(code, "private-error-text")

    monkeypatch.setattr(get_face_service(app.config), "analyse_payload", reject)
    assert (
        client.post("/api/face/login", json={"image": "private-image"}).status_code
        == 400
    )
    text = metrics_text(app)
    assert f'facelogin_face_quality_failures_total{{reason="{code}"}} 1' in text
    assert (
        'facelogin_face_processing_duration_seconds_count{operation="login"} 1' in text
    )
    assert "private" not in text


def test_enrollment_quality_and_latency(app, client, logged_in, detector):
    logged_in()
    client.post("/api/face/register/start", json={"biometric_consent": True})
    detector.set_default([])
    assert (
        client.post("/api/face/register", json={"image": make_frame()}).status_code
        == 400
    )
    text = metrics_text(app)
    assert 'facelogin_face_quality_failures_total{reason="no_face"} 1' in text
    assert (
        'facelogin_face_processing_duration_seconds_count{operation="enrollment"} 1'
        in text
    )


def test_liveness_failure_categories(liveness_app, client, detector, monkeypatch):
    detector.set_default([FakeFace(make_embedding(1), centered_bbox())])
    payload = {"image": make_frame()}
    assert client.post("/api/face/login", json=payload).status_code == 409
    client.post("/api/face/login/challenge")
    monkeypatch.setattr(
        liveness, "evaluate", lambda *args: (False, "private-liveness-detail")
    )
    assert client.post("/api/face/login", json=payload).status_code == 200
    liveness_app.config["LIVENESS_MAX_ATTEMPTS"] = 1
    assert client.post("/api/face/login", json=payload).status_code == 401
    text = metrics_text(liveness_app)
    for reason in ("challenge_expired", "step_rejected", "attempts_exhausted"):
        assert f'facelogin_face_liveness_failures_total{{reason="{reason}"}} 1' in text
    assert "private-liveness-detail" not in text


@pytest.mark.parametrize("reason", ["ambiguous", "no_match", "no_enrolled_faces"])
def test_uncertain_matches_only_count_ambiguity(
    app, client, detector, monkeypatch, reason
):
    detector.set_default([FakeFace(make_embedding(1), centered_bbox())])
    monkeypatch.setattr(
        identity_service,
        "identify",
        lambda probes: MatchResult(False, None, 0.123456, 0.123457, reason),
    )
    assert (
        client.post("/api/face/login", json={"image": make_frame()}).status_code == 401
    )
    text = metrics_text(app)
    assert (
        f'facelogin_face_uncertain_matches_total{{reason="ambiguous"}} {int(reason == "ambiguous")}'
        in text
    )
    assert "0.123456" not in text
    assert "0.123457" not in text


def test_final_confirmation_failure(app, client, detector, monkeypatch, make_user):
    user = make_user("private-username")
    detector.set_default([FakeFace(make_embedding(1), centered_bbox())])
    monkeypatch.setattr(
        identity_service,
        "identify",
        lambda probes: MatchResult(True, user.id, 0.1, None, "matched"),
    )
    monkeypatch.setattr(
        identity_service, "verify_against_user", lambda *args: (False, 0.987654)
    )
    assert (
        client.post("/api/face/login", json={"image": make_frame()}).status_code == 401
    )
    text = metrics_text(app)
    assert (
        'facelogin_face_uncertain_matches_total{reason="final_confirmation"} 1' in text
    )
    assert "private-username" not in text
    assert "0.987654" not in text


def test_metric_labels_reject_arbitrary_input(app):
    record_face_failure("quality_failures", "private-image-data")
    record_face_failure("private-category", "bad_image")
    app.extensions["facelogin.metrics"].observe_face_duration("private-operation", 1)
    assert "private" not in metrics_text(app)


def test_latency_is_recorded_on_unexpected_failure(app):
    @measure_face_processing("login")
    def fail():
        raise RuntimeError("private-error")

    with pytest.raises(RuntimeError):
        fail()
    text = metrics_text(app)
    assert (
        'facelogin_face_processing_duration_seconds_count{operation="login"} 1' in text
    )
    assert 'operation="login",le="+Inf"} 1' in text
    assert "private-error" not in text


def test_face_metrics_are_thread_safe():
    from concurrent.futures import ThreadPoolExecutor

    metrics = ApplicationMetrics()
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(
            executor.map(
                lambda _: metrics.observe_face_duration("login", 0.1), range(100)
            )
        )
    assert (
        'facelogin_face_processing_duration_seconds_count{operation="login"} 100'
        in metrics.render(False)
    )
