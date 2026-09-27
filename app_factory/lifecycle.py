import os
from pathlib import Path

from werkzeug.middleware.proxy_fix import ProxyFix


def ensure_runtime_lifecycle(app) -> None:
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    if app.config.get("TRUSTED_PROXY_COUNT", 0) > 0:
        count = int(app.config["TRUSTED_PROXY_COUNT"])
        app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            app.wsgi_app, x_for=count, x_proto=count, x_host=count, x_port=count
        )


def preload_face_model(app) -> None:
    """Load InsightFace at start-up so the first sign-in is not slow."""
    from services.face_service import get_face_service

    try:
        get_face_service(app.config).load()
    except Exception as exc:  # pragma: no cover - environment dependent
        from startup_errors import classify_startup_failure, report_startup_failure
        failure = classify_startup_failure(exc, "model")
        app.extensions.setdefault("facelogin.startup_warnings", []).append(
            report_startup_failure(failure, fatal=False)
        )
