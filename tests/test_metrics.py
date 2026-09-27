import pytest
from sqlalchemy.exc import SQLAlchemyError

from services.metrics import ApplicationMetrics, record_database_failure
from utils.transactions import log_database_error


def scrape(app, client):
    app.config["METRICS_TOKEN"] = "test-monitor-token"
    response = client.get(
        "/metrics", headers={"Authorization": "Bearer test-monitor-token"}
    )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.get_data(as_text=True)


def test_metrics_are_disabled_and_authenticated(app, client):
    app.config["METRICS_TOKEN"] = ""
    assert client.get("/metrics").status_code == 404
    app.config["METRICS_TOKEN"] = "test-monitor-token"
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics?token=test-monitor-token").status_code == 401
    assert (
        client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    text = scrape(app, client)
    assert 'route="/metrics"' not in text


def test_request_latency_and_privacy(app, client):
    client.get("/login?password=private-secret")
    for i in range(10):
        client.get(f"/private-user-{i}")
    text = scrape(app, client)
    assert (
        'facelogin_http_requests_total{route="/login",method="GET",status="200"} 1'
        in text
    )
    assert (
        'facelogin_http_requests_total{route="unmatched",method="GET",status="404"} 10'
        in text
    )
    assert (
        'facelogin_http_request_duration_seconds_count{route="/login",method="GET"} 1'
        in text
    )
    assert 'le="+Inf"' in text
    assert "private-secret" not in text
    assert "private-user" not in text


def test_login_outcomes(app, client, logged_in):
    logged_in()
    client.post("/logout")
    client.post("/login", data={"username": "alice", "password": "wrong"})
    text = scrape(app, client)
    assert (
        'facelogin_login_outcomes_total{method="password",outcome="success"} 1' in text
    )
    assert (
        'facelogin_login_outcomes_total{method="password",outcome="failure"} 1' in text
    )
    assert "alice" not in text


def test_database_errors_and_rate_limits(app, client):
    @app.get("/test-db-error")
    def fail_database():
        try:
            raise SQLAlchemyError("private-db-credentials")
        except SQLAlchemyError:
            log_database_error()
            raise

    @app.get("/test-rate-limit")
    def limited():
        return "limited", 429

    assert client.get("/test-db-error").status_code == 503
    assert client.get("/test-rate-limit").status_code == 429
    text = scrape(app, client)
    assert "facelogin_database_failures_total 1" in text
    assert (
        'facelogin_http_errors_total{route="/test-db-error",method="GET",status="503"} 1'
        in text
    )
    assert (
        'facelogin_rate_limits_total{route="/test-rate-limit",method="GET",status="429"} 1'
        in text
    )
    assert "private-db-credentials" not in text
    client.get("/test-db-error")
    assert "facelogin_database_failures_total 2" in scrape(app, client)


def test_model_status_scrape_never_loads_model(app, client, monkeypatch):
    from services.face_service import get_face_service

    service = get_face_service(app.config)
    monkeypatch.setattr(
        service, "load", lambda: pytest.fail("scraping must not load models")
    )
    assert "facelogin_face_model_loaded 0" in scrape(app, client)
    service._analysis = object()
    assert "facelogin_face_model_loaded 1" in scrape(app, client)


def test_metrics_are_app_local(app):
    metrics = ApplicationMetrics()
    assert metrics is not app.extensions["facelogin.metrics"]
    record_database_failure()
    assert metrics.database_failures == 0


def test_dynamic_routes_use_templates(app, client):
    @app.get("/test-account/<int:account_id>")
    def account(account_id):
        return "ok"

    client.get("/test-account/987654321")
    text = scrape(app, client)
    assert 'route="/test-account/<int:account_id>"' in text
    assert "987654321" not in text


def test_early_csrf_rejections_are_measured(strict_app):
    client = strict_app.test_client()
    assert client.post("/login", data={"username": "private-name"}).status_code == 400
    text = scrape(strict_app, client)
    assert (
        'facelogin_http_requests_total{route="/login",method="POST",status="400"} 1'
        in text
    )
    assert "private-name" not in text


def test_histogram_is_cumulative_and_methods_bounded():
    metrics = ApplicationMetrics()
    metrics.observe_request("unmatched", "private-method", 200, 0.03)
    text = metrics.render(False)
    assert 'method="OTHER"' in text
    assert 'le="0.01"} 0' in text
    assert 'le="0.05"} 1' in text
    assert 'le="+Inf"} 1' in text
