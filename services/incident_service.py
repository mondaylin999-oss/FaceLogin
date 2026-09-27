"""Server-controlled incident policy; never read toggles from user input."""


def _enabled(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def incident_safe_mode(config):
    return _enabled(config.get("INCIDENT_SAFE_MODE", False))


def face_login_enabled(config):
    return not incident_safe_mode(config) and _enabled(
        config.get("FEATURE_FACE_LOGIN_ENABLED", True)
    )
