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
from app_factory.version import get_app_version_metadata
from app_factory.extensions import init_extensions
from app_factory.lifecycle import ensure_runtime_lifecycle, preload_face_model
from app_factory.logging_setup import configure_logging
from app_factory.routes import register_blueprints
from app_factory.security import register_error_handlers, register_request_hooks

logger = logging.getLogger("facelogin")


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
    config_class = get_config(config_name)
    app.config.from_object(config_class)
    if overrides:
        app.config.update(overrides)

    app_dependencies = AppDependencies.from_mapping(dependencies)
    app_dependencies.apply_to_config(app.config)
    app.extensions["facelogin.dependencies"] = app_dependencies

    app_capabilities = detect_environment_capabilities(app.config, app_name=app.name)
    app.extensions["facelogin.environment"] = app_capabilities
    app.config["ENVIRONMENT_CAPABILITIES"] = app_capabilities.to_dict()

    feature_flags = resolve_feature_flags(app.config, app_capabilities.to_dict())
    app.extensions["facelogin.features"] = feature_flags
    app.config["FEATURE_FLAGS"] = feature_flags.to_dict()

    app_version = get_app_version_metadata(app.config)
    app.extensions["facelogin.version"] = app_version
    app.config["APP_VERSION_METADATA"] = app_version.to_dict()

    validate_secret_key(app)
    validate_app_config(app)
    configure_logging(app)
    configure_sessions(app)
    init_extensions(app)
    register_blueprints(app)
    register_error_handlers(app)
    register_request_hooks(app)
    register_cli(app)

    ensure_runtime_lifecycle(app)

    logger.info(
        "FaceLogin started | env=%s | debug=%s | db=%s | liveness=%s | threshold=%.2f",
        app.config["ENV_NAME"],
        app.debug,
        safe_db_label(app.config["SQLALCHEMY_DATABASE_URI"]),
        app.config["LIVENESS_ENABLED"],
        app.config["FACE_DISTANCE_THRESHOLD"],
    )

    if app.config["FACE_EAGER_LOAD"] and not app.config["TESTING"]:
        preload_face_model(app)

    return app
