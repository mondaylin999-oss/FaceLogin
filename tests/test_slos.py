import pytest

from services.metrics import ApplicationMetrics
from services.slo_service import evaluate_slos, load_slo_definitions


def sample(good=1000, total=1000, coverage=1, days=30):
    return {"good": good, "total": total, "coverage": coverage, "window_days": days}


def test_slo_definitions_cover_required_objectives_and_existing_buckets():
    definitions = load_slo_definitions()
    assert definitions["window_days"] == 30
    objectives = definitions["objectives"]
    assert {item["id"] for item in objectives} == {
        "availability",
        "web_latency",
        "face_latency",
        "server_error_rate",
        "authentication_success",
    }
    for item in objectives:
        assert 0 < item["target"] < 1
        assert item["minimum_samples"] > 0
        if "threshold_seconds" in item:
            assert item["threshold_seconds"] in ApplicationMetrics.BUCKETS


def test_no_measurements_are_unknown_not_success():
    result = evaluate_slos({})
    assert len(result) == 5
    assert all(item["status"] == "unknown" for item in result)


@pytest.mark.parametrize(
    "good,status", [(995, "met"), (994, "breached"), (1000, "met")]
)
def test_availability_boundary_and_budget(good, status):
    result = evaluate_slos({"availability": sample(good)})[0]
    assert result["status"] == status
    assert result["error_budget_events"] == pytest.approx(5)
    assert result["budget_remaining_events"] == pytest.approx(5 - (1000 - good))


@pytest.mark.parametrize(
    "value", [sample(total=0, good=0), sample(coverage=0.9), sample(days=1)]
)
def test_incomplete_data_not_passed(value):
    assert evaluate_slos({"availability": value})[0]["status"] == "unknown"


@pytest.mark.parametrize(
    "value",
    [
        sample(good=1001),
        sample(good=-1),
        sample(good=True),
        sample(coverage=float("nan")),
    ],
)
def test_invalid_aggregate_counts_rejected(value):
    with pytest.raises(ValueError, match="Invalid aggregate"):
        evaluate_slos({"availability": value})


def test_authentication_uses_controlled_attempts_not_raw_login_failures():
    definitions = load_slo_definitions()
    auth = next(
        item
        for item in definitions["objectives"]
        if item["id"] == "authentication_success"
    )
    assert auth["source"] == "controlled_valid_authentication_attempts"
    assert "facelogin_login_outcomes_total" not in auth["source"]
    result = evaluate_slos({"authentication_success": sample(980)})[-1]
    assert result["status"] == "breached"
    assert result["budget_consumed_ratio"] == pytest.approx(2)


def test_target_boundary_has_exactly_zero_remaining_budget():
    result = evaluate_slos({"availability": sample(995)})[0]
    assert result["budget_remaining_events"] == 0
    assert result["budget_consumed_ratio"] == 1


@pytest.mark.parametrize("measurements", [[], {"availability": "private-payload"}])
def test_wrong_input_types_are_rejected(measurements):
    with pytest.raises(ValueError, match="Invalid aggregate"):
        evaluate_slos(measurements)
