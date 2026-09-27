"""Offline alert evaluation; collection, hold state and delivery are external."""

import json
import math
from collections.abc import Mapping
from pathlib import Path


def load_alert_definitions():
    return json.loads(
        (Path(__file__).resolve().parents[1] / "deploy" / "ALERTS.json").read_text(
            encoding="utf-8"
        )
    )


def _number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= 1e15
        and math.isfinite(value)
    )


def evaluate_alerts(measurements, definitions=None):
    if not isinstance(measurements, Mapping):
        raise ValueError("Invalid aggregate alert measurements")
    definitions = definitions or load_alert_definitions()
    results = []
    for rule in definitions["rules"]:
        result = {"id": rule["id"], "severity": rule["severity"], "state": "unknown"}
        sample = measurements.get(rule["id"])
        fields = ("window_seconds", "age_seconds", "hold_seconds", *rule["conditions"])
        if sample is not None and (
            not isinstance(sample, Mapping)
            or any(not _number(sample.get(field)) for field in fields)
        ):
            raise ValueError("Invalid aggregate alert measurements")
        if sample is None:
            result["reason"] = "missing_measurement"
        elif (
            sample["window_seconds"] != rule["window_seconds"]
            or sample["age_seconds"] > definitions["maximum_measurement_age_seconds"]
        ):
            result["reason"] = "stale_or_incorrect_window"
        elif any(
            sample[field] > 1
            for field in (
                "failure_ratio",
                "error_ratio",
                "model_required",
                "model_loaded",
            )
            if field in rule["conditions"]
        ):
            raise ValueError("Invalid aggregate alert measurements")
        else:
            triggered = all(
                (
                    sample[field] >= condition["gte"]
                    if "gte" in condition
                    else sample[field] == condition["eq"]
                )
                for field, condition in rule["conditions"].items()
            )
            result["state"] = (
                "inactive"
                if not triggered
                else (
                    "firing"
                    if sample["hold_seconds"] >= rule["hold_seconds"]
                    else "pending"
                )
            )
            if triggered:
                result["remediation"] = rule["remediation"]
        results.append(result)
    return results
