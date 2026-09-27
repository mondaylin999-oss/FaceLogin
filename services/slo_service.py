"""Offline evaluation of aggregate SLO counts, not a production monitor."""

import json
import math
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path


def load_slo_definitions():
    return json.loads(
        (Path(__file__).resolve().parents[1] / "deploy" / "SLOS.json").read_text(
            encoding="utf-8"
        )
    )


def evaluate_slos(measurements, definitions=None):
    """Input counts must come from a durable, correctly scoped rolling window.

    Each objective accepts only aggregate good/total counts, coverage and days.
    No request, account, image, token, or credential data is needed or returned.
    """
    definitions = definitions or load_slo_definitions()
    if not isinstance(measurements, Mapping):
        raise ValueError("Invalid aggregate SLO measurement")
    results = []
    for objective in definitions["objectives"]:
        result = {
            "id": objective["id"],
            "target": objective["target"],
            "status": "unknown",
        }
        sample = measurements.get(objective["id"])
        if sample is None:
            result["reason"] = "missing_measurement"
        else:
            if not isinstance(sample, Mapping):
                raise ValueError("Invalid aggregate SLO measurement")
            good, total = sample.get("good"), sample.get("total")
            coverage = sample.get("coverage")
            if (
                type(good) is not int
                or type(total) is not int
                or not 0 <= good <= total
                or not isinstance(coverage, (int, float))
                or isinstance(coverage, bool)
                or not 0 <= coverage <= 1
                or not math.isfinite(coverage)
            ):
                raise ValueError("Invalid aggregate SLO measurement")
            if (
                sample.get("window_days") != definitions["window_days"]
                or coverage < definitions["minimum_coverage"]
                or total < objective["minimum_samples"]
            ):
                result["reason"] = "insufficient_window_coverage_or_samples"
            else:
                ratio = good / total
                bad = total - good
                allowed_bad = Decimal(total) * (1 - Decimal(str(objective["target"])))
                result.update(
                    {
                        "status": (
                            "met"
                            if Decimal(good)
                            >= Decimal(total) * Decimal(str(objective["target"]))
                            else "breached"
                        ),
                        "good_ratio": ratio,
                        "bad_events": bad,
                        "error_budget_events": float(allowed_bad),
                        "budget_remaining_events": float(allowed_bad - bad),
                        "budget_consumed_ratio": float(bad / allowed_bad),
                    }
                )
        results.append(result)
    return results
