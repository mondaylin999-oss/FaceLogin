import logging
import os
from pathlib import Path

from flask import Flask

from config import get_config
from app_factory.cli import register_cli
from app_factory.configuration import (
    configure_sessions,
    safe_db_label,
    validate_app_config,
    validate_secret_key,
)
from app_factory.dependencies import AppDependencies
from app_factory.environment import detect_environment_capabilities
from app_factory.features import resolve_feature_flags
from app_factory.runtime import resolve_runtime_context
from app_factory.version import get_app_version_metadata
from app_factory.extensions import init_extensions
from app_factory.lifecycle import ensure_runtime_lifecycle, preload_face_model
from app_factory.logging_setup import configure_logging
from services.metrics import configure_metrics
from app_factory.shutdown import configure_shutdown
from startup_errors import startup_call, startup_phase
from app_factory.routes import register_blueprints
from app_factory.security import register_error_handlers, register_request_hooks

logger = logging.getLogger("facelogin")


@startup_phase("dependency")
def create_app(
    config_name: str | None = None,
    overrides: dict | None = None,
    dependencies: dict | AppDependencies | None = None,
) -> Flask:
    """Build and configure the Flask application.

    ``dependencies`` accepts a mapping or :class:`AppDependencies` instance for
    face-recognition, database, clock, random, and storage implementations.
    """
    app = Flask("app", instance_relative_config=False)
    with startup_phase("configuration"):
        config_class = get_config(config_name)
        app.config.from_object(config_class)
        if overrides:
            app.config.update(overrides)

    app_dependencies = startup_call("configuration", AppDependencies.from_mapping, dependencies)
    app_dependencies.apply_to_config(app.config)
    app.extensions["facelogin.dependencies"] = app_dependencies

    runtime = startup_call("configuration", resolve_runtime_context, app.config, app.config, app.name)
    app.extensions["facelogin.runtime"] = runtime
    app.extensions["facelogin.environment"] = runtime.capabilities
    app.extensions["facelogin.features"] = runtime.feature_flags
    app.extensions["facelogin.version"] = runtime.version

    app.config["ENVIRONMENT_CAPABILITIES"] = runtime.capabilities.to_dict()
    app.config["FEATURE_FLAGS"] = runtime.feature_flags.to_dict()
    app.config["APP_VERSION_METADATA"] = runtime.version.to_dict()

    startup_call("configuration", validate_secret_key, app)
    startup_call("configuration", validate_app_config, app)
    startup_call("filesystem", configure_logging, app)
    startup_call("configuration", configure_sessions, app)
    configure_metrics(app)
    startup_call("dependency", init_extensions, app)
    startup_call("dependency", register_blueprints, app)
    register_error_handlers(app)
    register_request_hooks(app)
    register_cli(app)

    startup_call("filesystem", ensure_runtime_lifecycle, app)
    configure_shutdown(app)

    logger.info(
        "FaceLogin started | env=%s | debug=%s | db=%s | liveness=%s | threshold=%.2f",
        app.config["ENV_NAME"],
        app.debug,
        safe_db_label(app.config["SQLALCHEMY_DATABASE_URI"]),
        app.config["LIVENESS_ENABLED"],
        app.config["FACE_DISTANCE_THRESHOLD"],
        extra={"event": "application.started"},
    )

    from services.incident_service import incident_safe_mode
    if incident_safe_mode(app.config):
        logger.warning("Incident-safe mode enabled; face login disabled", extra={"event": "security.incident_safe_mode"})
    if app.config["FACE_EAGER_LOAD"] and not app.config["TESTING"] and not incident_safe_mode(app.config):
        preload_face_model(app)

    return app
