"""Fail-closed build gate for trusted, commit-bound release attestations."""

import argparse
import hashlib
import hmac
import json
import os
import re
import time

MAX_AGE_SECONDS = 900
MAX_BYTES = 16384


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def evaluate(environ, provider, now=None):
    """Return a fixed verdict; never return evidence, secrets or exception text."""
    now = time.time() if now is None else now
    try:
        raw = environ.get("RELEASE_EVIDENCE_JSON", "")
        key = environ.get("RELEASE_GATE_KEY", "")
        signature = environ.get("RELEASE_EVIDENCE_HMAC", "")
        if not raw or len(raw.encode()) > MAX_BYTES or len(key.encode()) < 32:
            return "missing_evidence"
        expected = hmac.new(key.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return "invalid_signature"
        report = json.loads(raw, object_pairs_hook=unique_object)
        if (
            not isinstance(report, dict)
            or type(report.get("version")) is not int
            or report.get("version") != 1
        ):
            return "invalid_evidence"
        commit_var, target_var = {
            "vercel": ("VERCEL_GIT_COMMIT_SHA", "VERCEL_PROJECT_ID"),
            "render": ("RENDER_GIT_COMMIT", "RENDER_SERVICE_ID"),
        }[provider]
        commit = environ.get(commit_var, "")
        target = environ.get(target_var, "")
        if (
            not re.fullmatch(r"[0-9a-f]{40}", commit)
            or not target
            or report.get("commit") != commit
            or report.get("target") != target
            or report.get("provider") != provider
            or report.get("environment") != "production"
        ):
            return "release_mismatch"
        issued = report.get("issued_at")
        if type(issued) is not int or not 0 <= now - issued <= MAX_AGE_SECONDS:
            return "stale_evidence"
        for check in ("migration", "readiness", "smoke", "schema_backward_compatible"):
            if report.get(check) is not True:
                return "checks_failed"
        metrics = report.get("error_rate")
        if not isinstance(metrics, dict):
            return "invalid_metrics"
        start, end, requests, errors = (
            metrics.get(field)
            for field in ("window_start", "window_end", "requests", "server_errors")
        )
        if (
            any(type(value) is not int for value in (start, end, requests, errors))
            or not 300 <= end - start <= MAX_AGE_SECONDS
            or not 0 <= issued - end <= 60
            or requests < 100
            or not 0 <= errors <= requests
        ):
            return "invalid_metrics"
        if errors * 100 > requests:
            return "error_rate_failed"
        return "allowed"
    except Exception:
        return "invalid_evidence"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("vercel", "render"), required=True)
    args = parser.parse_args()
    verdict = evaluate(os.environ, args.provider)
    allowed = verdict == "allowed"
    print(
        json.dumps(
            {
                "event": "deployment.promotion_gate",
                "allowed": allowed,
                "reason": verdict,
            },
            separators=(",", ":"),
        )
    )
    return 0 if allowed else 1


if __name__ == "__main__":
    raise SystemExit(main())
