import pytest
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError

from services.alert_service import evaluate_alerts, load_alert_definitions
from services.metrics import record_database_failure


def triggered(rule):
    return {
        "window_seconds": rule["window_seconds"],
        "age_seconds": 0,
        "hold_seconds": rule["hold_seconds"],
        **{
            field: value.get("gte", value.get("eq"))
            for field, value in rule["conditions"].items()
        },
    }


def test_all_rule_thresholds_trigger_at_exact_boundary():
    definitions = load_alert_definitions()
    samples = {rule["id"]: triggered(rule) for rule in definitions["rules"]}
    results = evaluate_alerts(samples)
    assert len(results) == 6
    assert all(item["state"] == "firing" and item["remediation"] for item in results)


def test_missing_data_not_treated_as_recovery():
    assert all(item["state"] == "unknown" for item in evaluate_alerts({}))


def test_hold_time_and_sample_guard():
    rule = load_alert_definitions()["rules"][0]
    sample = triggered(rule)
    sample["hold_seconds"] = 299
    assert evaluate_alerts({rule["id"]: sample})[0]["state"] == "pending"
    sample["attempts"] = 99
    assert evaluate_alerts({rule["id"]: sample})[0]["state"] == "inactive"


def test_optional_model_does_not_page():
    rule = load_alert_definitions()["rules"][1]
    sample = triggered(rule)
    sample["model_required"] = 0
    assert evaluate_alerts({rule["id"]: sample})[1]["state"] == "inactive"


@pytest.mark.parametrize("update", [{"age_seconds": 121}, {"window_seconds": 1}])
def test_stale_measurements_unknown(update):
    rule = load_alert_definitions()["rules"][0]
    sample = {**triggered(rule), **update}
    assert evaluate_alerts({rule["id"]: sample})[0]["state"] == "unknown"


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), -1, True, "private-token"]
)
def test_invalid_measurements_rejected_without_echo(value):
    rule = load_alert_definitions()["rules"][0]
    sample = triggered(rule)
    sample["failure_ratio"] = value
    with pytest.raises(ValueError, match="^Invalid aggregate alert measurements$"):
        evaluate_alerts({rule["id"]: sample})


def test_database_exhaustion_distinct_and_deduplicated(app):
    with app.test_request_context():
        record_database_failure(PoolTimeoutError("private-pool-error"))
        record_database_failure(PoolTimeoutError("private-pool-error"))
    metrics = app.extensions["facelogin.metrics"]
    assert metrics.database_failures == 1
    assert metrics.database_pool_timeouts == 1
    with app.test_request_context():
        record_database_failure(
            OperationalError("private-query", {}, Exception("private-password"))
        )
    assert metrics.database_failures == 2
    assert metrics.database_pool_timeouts == 1
    assert "private" not in metrics.render(False)


def test_face_engine_failure_is_counted(app, client, monkeypatch):
    from services.face_service import get_face_service

    def fail(payload):
        raise RuntimeError("private-model-message")

    monkeypatch.setattr(get_face_service(app.config), "analyse_payload", fail)
    assert (
        client.post("/api/face/login", json={"image": "private-image"}).status_code
        == 503
    )
    metrics = app.extensions["facelogin.metrics"]
    assert metrics.face_engine_failures == 1
    assert "private" not in metrics.render(False)


def test_cleanup_failure_emits_safe_event_and_exit(app, monkeypatch, caplog):
    from services import identity_service

    def fail():
        raise RuntimeError("private-filesystem-path")

    monkeypatch.setattr(identity_service, "purge_expired_images", fail)
    result = app.test_cli_runner().invoke(args=["purge-face-images"])
    assert result.exit_code != 0
    assert "private-filesystem-path" not in result.output
    assert any(
        getattr(record, "event", None) == "cleanup.face_images.failed"
        for record in caplog.records
    )


def test_cleanup_success_emits_completion_event(app, monkeypatch, caplog):
    from services import identity_service

    monkeypatch.setattr(identity_service, "purge_expired_images", lambda: 0)
    result = app.test_cli_runner().invoke(args=["purge-face-images"])
    assert result.exit_code == 0
    assert any(
        getattr(record, "event", None) == "cleanup.face_images.completed"
        for record in caplog.records
    )


def test_strict_purge_deletion_does_not_swallow_file_errors(app, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from services.identity_service import _delete_image

    def denied(*args, **kwargs):
        raise PermissionError("private-filesystem-path")

    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(PermissionError):
        _delete_image(SimpleNamespace(image_path="test-crop.jpg"), strict=True)


def test_alert_evaluation_cli_returns_firing_and_unknown_codes(app):
    import json

    samples = {
        rule["id"]: triggered(rule) for rule in load_alert_definitions()["rules"]
    }
    runner = app.test_cli_runner()
    firing = runner.invoke(args=["evaluate-alerts"], input=json.dumps(samples))
    assert firing.exit_code == 1
    assert all(item["state"] == "firing" for item in json.loads(firing.output))
    assert runner.invoke(args=["evaluate-alerts"], input="{}").exit_code == 2
    invalid = runner.invoke(args=["evaluate-alerts"], input="private-invalid-json")
    assert invalid.exit_code == 2
    assert "private-invalid-json" not in invalid.output
