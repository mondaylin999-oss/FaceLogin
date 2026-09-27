"""Bounded, process-local Prometheus metrics; never record request payloads."""

from collections import defaultdict
from threading import Lock
from time import perf_counter
from functools import wraps
import hmac
import json

from flask import (
    Response,
    abort,
    current_app,
    has_app_context,
    has_request_context,
    request,
)


class ApplicationMetrics:
    BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)

    def __init__(self):
        self.lock = Lock()
        self.requests = defaultdict(int)
        self.latency = defaultdict(lambda: [0, 0.0, [0] * len(self.BUCKETS)])
        self.logins = defaultdict(int)
        self.database_failures = 0
        self.database_pool_timeouts = 0
        self.face_engine_failures = 0
        self.face_failures = defaultdict(int)
        self.face_duration = defaultdict(lambda: [0, 0.0, [0] * len(self.BUCKETS)])

    def observe_face_duration(self, operation, elapsed):
        if operation not in {"enrollment", "login"}:
            return
        with self.lock:
            sample = self.face_duration[operation]
            sample[0] += 1
            sample[1] += elapsed
            for i, bound in enumerate(self.BUCKETS):
                sample[2][i] += elapsed <= bound

    def observe_request(self, route, method, status, elapsed):
        # Methods and status codes are supplied by clients/middleware, so bound them.
        method = (
            method
            if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
            else "OTHER"
        )
        status = str(status) if 100 <= status <= 599 else "500"
        with self.lock:
            self.requests[(route, method, status)] += 1
            sample = self.latency[(route, method)]
            sample[0] += 1
            sample[1] += elapsed
            for i, bound in enumerate(self.BUCKETS):
                sample[2][i] += elapsed <= bound

    def render(self, model_loaded):
        def labels(**values):
            return (
                "{"
                + ",".join(
                    f"{key}={json.dumps(str(value))}" for key, value in values.items()
                )
                + "}"
            )

        lines = []

        def family(name, kind, help_text):
            lines.extend([f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"])

        with self.lock:
            for name, predicate, help_text in (
                (
                    "facelogin_http_requests_total",
                    lambda s: True,
                    "Completed HTTP requests.",
                ),
                (
                    "facelogin_http_errors_total",
                    lambda s: int(s) >= 500,
                    "HTTP server error responses.",
                ),
                (
                    "facelogin_rate_limits_total",
                    lambda s: s == "429",
                    "HTTP rate-limit responses.",
                ),
            ):
                family(name, "counter", help_text)
                for (route, method, status), count in sorted(self.requests.items()):
                    if predicate(status):
                        lines.append(
                            f"{name}{labels(route=route, method=method, status=status)} {count}"
                        )
            name = "facelogin_http_request_duration_seconds"
            family(name, "histogram", "Time until HTTP response headers, in seconds.")
            for (route, method), (count, total, buckets) in sorted(
                self.latency.items()
            ):
                for bound, hits in zip(self.BUCKETS, buckets):
                    lines.append(
                        f"{name}_bucket{labels(route=route, method=method, le=bound)} {hits}"
                    )
                lines.extend(
                    [
                        f"{name}_bucket{labels(route=route, method=method, le='+Inf')} {count}",
                        f"{name}_count{labels(route=route, method=method)} {count}",
                        f"{name}_sum{labels(route=route, method=method)} {total}",
                    ]
                )
            family(
                "facelogin_login_outcomes_total",
                "counter",
                "Recorded authentication outcomes, independent of audit persistence.",
            )
            for method in ("password", "face", "passkey"):
                for outcome in ("success", "failure"):
                    lines.append(
                        f"facelogin_login_outcomes_total{labels(method=method, outcome=outcome)} {self.logins[(method, outcome)]}"
                    )
            family(
                "facelogin_database_failures_total",
                "counter",
                "Database failures observed at application boundaries; deduplicated per request.",
            )
            lines.append(f"facelogin_database_failures_total {self.database_failures}")
            family(
                "facelogin_database_pool_timeouts_total",
                "counter",
                "SQLAlchemy pool checkout timeouts; deduplicated per request.",
            )
            lines.append(
                f"facelogin_database_pool_timeouts_total {self.database_pool_timeouts}"
            )
            family(
                "facelogin_face_engine_failures_total",
                "counter",
                "Face engine preload or frame-processing runtime failures.",
            )
            lines.append(
                f"facelogin_face_engine_failures_total {self.face_engine_failures}"
            )
            family(
                "facelogin_face_model_loaded",
                "gauge",
                "Whether the face model is loaded in this process; scraping never loads it.",
            )
            lines.append(f"facelogin_face_model_loaded {int(model_loaded)}")
            for category, reasons in FACE_FAILURE_REASONS.items():
                name = f"facelogin_face_{category}_total"
                family(
                    name,
                    "counter",
                    "Aggregate face events with fixed reasons; no biometric payloads.",
                )
                for reason in reasons:
                    lines.append(
                        f"{name}{labels(reason=reason)} {self.face_failures[(category, reason)]}"
                    )
            name = "facelogin_face_processing_duration_seconds"
            family(
                name,
                "histogram",
                "Face frame handler time including model, liveness, matching and persistence.",
            )
            for operation, (count, total, buckets) in sorted(
                self.face_duration.items()
            ):
                for bound, hits in zip(self.BUCKETS, buckets):
                    lines.append(
                        f"{name}_bucket{labels(operation=operation, le=bound)} {hits}"
                    )
                lines.extend(
                    [
                        f"{name}_bucket{labels(operation=operation, le='+Inf')} {count}",
                        f"{name}_count{labels(operation=operation)} {count}",
                        f"{name}_sum{labels(operation=operation)} {total}",
                    ]
                )
        return "\n".join(lines) + "\n"


FACE_FAILURE_REASONS = {
    "quality_failures": (
        "bad_image",
        "no_face",
        "multiple_faces",
        "low_confidence",
        "too_far",
        "too_close",
        "blurry",
    ),
    "liveness_failures": ("step_rejected", "challenge_expired", "attempts_exhausted"),
    "uncertain_matches": ("ambiguous", "final_confirmation"),
}


def record_face_failure(category, reason):
    """Accept only fixed categories/reasons, never raw errors or face data."""
    if has_app_context() and reason in FACE_FAILURE_REASONS.get(category, ()):
        metrics = current_app.extensions["facelogin.metrics"]
        with metrics.lock:
            metrics.face_failures[(category, reason)] += 1


def measure_face_processing(operation):
    """Time frame handlers, including failures, without inspecting arguments/results."""

    def decorate(handler):
        @wraps(handler)
        def measured(*args, **kwargs):
            started = perf_counter()
            try:
                return handler(*args, **kwargs)
            finally:
                if has_app_context():
                    current_app.extensions["facelogin.metrics"].observe_face_duration(
                        operation, perf_counter() - started
                    )

        return measured

    return decorate


def record_login_outcome(method, success):
    if has_app_context() and method in {"password", "face", "passkey"}:
        metrics = current_app.extensions["facelogin.metrics"]
        with metrics.lock:
            metrics.logins[(method, "success" if success else "failure")] += 1


def record_face_engine_failure():
    if has_app_context():
        metrics = current_app.extensions["facelogin.metrics"]
        with metrics.lock:
            metrics.face_engine_failures += 1


def record_database_failure(error=None):
    if not has_app_context():
        return
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    is_pool_timeout = isinstance(error, PoolTimeoutError)
    metrics = current_app.extensions["facelogin.metrics"]
    environment = request.environ if has_request_context() else {}
    with metrics.lock:
        if not environment.get("facelogin.metrics_database_failure"):
            metrics.database_failures += 1
            environment["facelogin.metrics_database_failure"] = True
        if is_pool_timeout and not environment.get("facelogin.metrics_pool_timeout"):
            metrics.database_pool_timeouts += 1
            environment["facelogin.metrics_pool_timeout"] = True


def configure_metrics(app):
    metrics = ApplicationMetrics()
    app.extensions["facelogin.metrics"] = metrics

    @app.before_request
    def identify_metric_route():
        # URL templates only: never paths, query strings, usernames or IDs.
        request.environ["facelogin.metric_route"] = (
            request.url_rule.rule if request.url_rule else "unmatched"
        )

    @app.get("/metrics")
    def scrape_metrics():
        token = app.config.get("METRICS_TOKEN", "")
        if not token:
            abort(404)
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
            abort(401)
        from services.face_service import get_face_service

        loaded = bool(get_face_service(app.config).is_loaded)
        response = Response(
            metrics.render(loaded),
            content_type="text/plain; version=0.0.4; charset=utf-8",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    original = app.wsgi_app

    def measured_app(environ, start_response):
        started = perf_counter()
        observed = False

        def observe(status):
            nonlocal observed
            if not observed and environ.get("PATH_INFO") != "/metrics":
                observed = True
                metrics.observe_request(
                    environ.get("facelogin.metric_route", "unmatched"),
                    environ.get("REQUEST_METHOD", "OTHER"),
                    status,
                    perf_counter() - started,
                )

        def measured_start_response(status, headers, exc_info=None):
            result = start_response(status, headers, exc_info)
            observe(int(status.split()[0]))
            return result

        try:
            return original(environ, measured_start_response)
        except Exception:
            observe(500)
            raise

    app.wsgi_app = measured_app
