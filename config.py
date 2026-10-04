"""
Configuration objects for FaceLogin.

Everything that differs between machines or that is a secret is read from the
environment (see ``.env.example``).  Nothing sensitive is hard-coded here.

Three configurations are provided:

* :class:`DevelopmentConfig` -- what ``python app.py`` uses on your laptop.
* :class:`ProductionConfig`  -- what a real deployment behind HTTPS uses.
* :class:`TestingConfig`     -- used by ``pytest``; SQLite in memory, no
  webcam, no InsightFace, no rate limiting.

The active configuration is chosen by the ``FLASK_ENV`` environment variable
and resolved by :func:`get_config`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Type

from dotenv import load_dotenv

# --------------------------------------------------------------------------
# Load .env before any os.environ lookup below.
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    """Read a boolean from the environment ("1", "true", "yes" are all True)."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    """Read an int from the environment, falling back to *default* if unset/invalid."""
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    """Read a float from the environment, falling back to *default* if unset/invalid."""
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class BaseConfig:
    """Settings shared by every environment."""

    METRICS_TOKEN = os.environ.get("METRICS_TOKEN", "")
    READINESS_REQUIRE_FACE_MODEL = _env_bool("READINESS_REQUIRE_FACE_MODEL", True)
    DIAGNOSTICS_USER_IDS = os.environ.get("DIAGNOSTICS_USER_IDS", "")
    INCIDENT_SAFE_MODE = _env_bool("INCIDENT_SAFE_MODE", False)

    # -- Paths -------------------------------------------------------------
    BASE_DIR: Path = BASE_DIR
    #: Raw face crops (only written when STORE_FACE_IMAGES=True).  Deliberately
    #: OUTSIDE ``static/`` so the web server can never serve them directly.
    UPLOAD_FOLDER: Path = BASE_DIR / "uploads" / "faces"
    LOG_DIR: Path = BASE_DIR / "logs"

    # -- Core Flask --------------------------------------------------------
    SECRET_KEY: str = os.environ.get("SECRET_KEY", "")
    #: Reject request bodies larger than this.  A 640x480 JPEG data URL is
    #: ~60 KB, so 8 MB is generous and still stops trivial memory abuse.
    MAX_CONTENT_LENGTH: int = _env_int("MAX_CONTENT_LENGTH_MB", 8) * 1024 * 1024
    JSON_SORT_KEYS: bool = False

    # -- Database ----------------------------------------------------------
    SQLALCHEMY_DATABASE_URI: str = os.environ.get(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/face_login"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False
    SQLALCHEMY_ENGINE_OPTIONS: dict[str, Any] = {
        # Recycle connections before PostgreSQL's own idle timeout can kill
        # them, and check liveness before handing a connection to a request.
        "pool_pre_ping": True,
        "pool_recycle": 280,
    }

    # -- Session / cookies -------------------------------------------------
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = _env_bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY: bool = True
    REMEMBER_COOKIE_SAMESITE: str = "Lax"
    #: SESSION_LIFETIME_MINUTES remains a backward-compatible fallback.
    SESSION_ABSOLUTE_TIMEOUT_MINUTES: int = _env_int(
        "SESSION_ABSOLUTE_TIMEOUT_MINUTES", _env_int("SESSION_LIFETIME_MINUTES", 60)
    )
    SESSION_IDLE_TIMEOUT_MINUTES: int = _env_int("SESSION_IDLE_TIMEOUT_MINUTES", 15)
    PERMANENT_SESSION_LIFETIME_MINUTES: int = SESSION_ABSOLUTE_TIMEOUT_MINUTES
    #: Limit database writes while still keeping recent activity useful.
    SESSION_ACTIVITY_UPDATE_SECONDS: int = _env_int(
        "SESSION_ACTIVITY_UPDATE_SECONDS", 60
    )

    # -- CSRF (Flask-WTF) --------------------------------------------------
    WTF_CSRF_ENABLED: bool = True
    WTF_CSRF_TIME_LIMIT: int = _env_int("CSRF_TIME_LIMIT_SECONDS", 7200)

    # -- Rate limiting (Flask-Limiter) -------------------------------------
    RATELIMIT_ENABLED: bool = _env_bool("RATELIMIT_ENABLED", True)
    #: "memory://" is fine for a single process.  Use redis://... if you run
    #: more than one worker, otherwise each worker counts separately.
    RATELIMIT_STORAGE_URI: str = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_LOGIN: str = os.environ.get(
        "RATELIMIT_LOGIN", "10 per minute; 60 per hour"
    )
    RATELIMIT_FACE_LOGIN: str = os.environ.get(
        "RATELIMIT_FACE_LOGIN", "20 per minute; 200 per hour"
    )
    RATELIMIT_REGISTER: str = os.environ.get(
        "RATELIMIT_REGISTER", "5 per minute; 30 per hour"
    )

    # -- Account lockout / brute-force protection ---------------------------
    LOGIN_LOCKOUT_THRESHOLD: int = _env_int("LOGIN_LOCKOUT_THRESHOLD", 5)
    LOGIN_LOCKOUT_SECONDS: int = _env_int("LOGIN_LOCKOUT_SECONDS", 300)
    LOGIN_LOCKOUT_MAX_SECONDS: int = _env_int("LOGIN_LOCKOUT_MAX_SECONDS", 3600)
    LOGIN_LOCKOUT_REVEAL: bool = _env_bool("LOGIN_LOCKOUT_REVEAL", True)

    # -- WebAuthn passkeys -------------------------------------------------
    WEBAUTHN_RP_NAME: str = os.environ.get("WEBAUTHN_RP_NAME", "FaceLogin")
    #: Leave blank to use the current request host. Set this to the canonical
    #: hostname in production if the app is served through multiple aliases.
    WEBAUTHN_RP_ID: str = os.environ.get("WEBAUTHN_RP_ID", "")
    #: Comma-separated HTTPS origins accepted during verification.
    WEBAUTHN_ORIGINS: str = os.environ.get("WEBAUTHN_ORIGINS", "")
    WEBAUTHN_TIMEOUT_MS: int = _env_int("WEBAUTHN_TIMEOUT_MS", 60000)

    # -- Face recognition --------------------------------------------------
    #: Cosine DISTANCE threshold.  distance = 1 - cosine_similarity, so it runs
    #: from 0.0 (identical) to 2.0 (opposite).  A candidate is only accepted
    #: when its distance is <= this value.  Lower = stricter.  Use
    #: verify/tune_threshold.py to choose a value from real data.
    FACE_DISTANCE_THRESHOLD: float = _env_float("FACE_DISTANCE_THRESHOLD", 0.50)
    #: The best match must beat the best match belonging to *another* user by
    #: at least this much distance, otherwise the attempt is rejected as
    #: ambiguous.  This is what stops look-alikes from being confused.
    FACE_MATCH_MARGIN: float = _env_float("FACE_MATCH_MARGIN", 0.05)
    #: How many samples a user enrols.
    MAX_FACE_SAMPLES: int = _env_int("MAX_FACE_SAMPLES", 5)
    MIN_FACE_SAMPLES: int = _env_int("MIN_FACE_SAMPLES", 3)
    #: During one enrolment run every sample must be within this distance of
    #: the first one, so two different people cannot be enrolled as one user.
    FACE_ENROLL_CONSISTENCY_MAX: float = _env_float("FACE_ENROLL_CONSISTENCY_MAX", 0.75)
    #: Refuse to enrol a face that already belongs to a different account.
    FACE_REJECT_DUPLICATE_IDENTITY: bool = _env_bool(
        "FACE_REJECT_DUPLICATE_IDENTITY", True
    )
    #: Enable only after school records and verification migrations are applied.
    SCHOOL_ENROLLMENT_ENABLED: bool = _env_bool("SCHOOL_ENROLLMENT_ENABLED", False)
    #: Enable only after the attendance-window migration is applied.
    SCHOOL_ATTENDANCE_ENABLED: bool = _env_bool("SCHOOL_ATTENDANCE_ENABLED", False)
    #: Required before new scans can write a provisional needs_review status.
    SCHOOL_ATTENDANCE_REVIEW_ENABLED: bool = _env_bool(
        "SCHOOL_ATTENDANCE_REVIEW_ENABLED", False
    )
    SCHOOL_CHECKIN_WINDOW_MINUTES: int = _env_int("SCHOOL_CHECKIN_WINDOW_MINUTES", 10)
    #: Enable after the student-safeguards schema migration is applied.
    SCHOOL_SAFEGUARDS_ENABLED: bool = _env_bool("SCHOOL_SAFEGUARDS_ENABLED", False)
    #: Operator sign-off is required; these references are not legal validation.
    SCHOOL_BIOMETRIC_APPROVED: bool = _env_bool("SCHOOL_BIOMETRIC_APPROVED", False)
    #: Separate sign-off for a real-world school pilot; never inferred from tests.
    SCHOOL_PILOT_APPROVED: bool = _env_bool("SCHOOL_PILOT_APPROVED", False)
    SCHOOL_PILOT_REPORT_REFERENCE: str = os.environ.get(
        "SCHOOL_PILOT_REPORT_REFERENCE", ""
    )
    SCHOOL_PILOT_REVIEW_BY: str = os.environ.get("SCHOOL_PILOT_REVIEW_BY", "")
    SCHOOL_BIOMETRIC_APPROVAL_REFERENCE: str = os.environ.get(
        "SCHOOL_BIOMETRIC_APPROVAL_REFERENCE", ""
    )
    SCHOOL_PRIVACY_ASSESSMENT_REFERENCE: str = os.environ.get(
        "SCHOOL_PRIVACY_ASSESSMENT_REFERENCE", ""
    )
    SCHOOL_BIOMETRIC_JURISDICTION: str = os.environ.get(
        "SCHOOL_BIOMETRIC_JURISDICTION", ""
    )
    SCHOOL_BIOMETRIC_RETENTION_DAYS: int = _env_int(
        "SCHOOL_BIOMETRIC_RETENTION_DAYS", 0
    )
    SCHOOL_MANUAL_ATTENDANCE_ENABLED: bool = _env_bool(
        "SCHOOL_MANUAL_ATTENDANCE_ENABLED", False
    )
    #: Detector input size (width, height).  640 is the InsightFace default.
    FACE_DET_SIZE: int = _env_int("FACE_DET_SIZE", 640)
    #: Minimum detector confidence for a detection to be used at all.
    FACE_DET_SCORE_MIN: float = _env_float("FACE_DET_SCORE_MIN", 0.60)
    #: A detected face must occupy at least this fraction of the frame's
    #: shorter side, otherwise the user is asked to move closer.
    FACE_MIN_RATIO: float = _env_float("FACE_MIN_RATIO", 0.18)
    #: ...and at most this fraction, otherwise they are asked to move back.
    FACE_MAX_RATIO: float = _env_float("FACE_MAX_RATIO", 0.90)
    #: Reject very blurry frames (variance of Laplacian).  0 disables the check.
    FACE_BLUR_MIN_VARIANCE: float = _env_float("FACE_BLUR_MIN_VARIANCE", 45.0)

    # -- InsightFace model -------------------------------------------------
    #: "buffalo_l" (326 MB, most accurate, includes 3D landmarks so head pose
    #: is measured directly) or "buffalo_sc" (16 MB, detection + recognition
    #: only). Both produce 512-dimension embeddings, so the storage format and
    #: the distance maths are identical; only accuracy differs.
    #: See insightface_model/README.md for model-pack setup.
    INSIGHTFACE_MODEL: str = os.environ.get("INSIGHTFACE_MODEL", "buffalo_l")
    #: Where InsightFace looks for (and downloads) model packs. It expects a
    #: "models/<pack name>/" folder underneath.  Leave blank to use the
    #: project-local `insightface_model/` folder when it exists, and otherwise
    #: fall back to InsightFace's own default (~/.insightface).
    #: Pointing this at a folder you ship yourself means no 326 MB download on
    #: first run, and the app works with no internet access at all.
    INSIGHTFACE_ROOT: str = os.environ.get("INSIGHTFACE_ROOT", "")
    INSIGHTFACE_HOME: str = os.environ.get("INSIGHTFACE_HOME", "")
    #: "CPUExecutionProvider" unless you deliberately configured CUDA.
    INSIGHTFACE_PROVIDERS: str = os.environ.get(
        "INSIGHTFACE_PROVIDERS", "CPUExecutionProvider"
    )
    #: Load the model during app start-up (slower boot, fast first login) or on
    #: first use (fast boot, slow first login).
    FACE_EAGER_LOAD: bool = _env_bool("FACE_EAGER_LOAD", True)

    # -- Liveness ----------------------------------------------------------
    LIVENESS_ENABLED: bool = _env_bool("LIVENESS_ENABLED", True)
    #: How many random challenges the user must pass in one login attempt.
    LIVENESS_CHALLENGE_COUNT: int = _env_int("LIVENESS_CHALLENGE_COUNT", 2)
    #: A challenge session expires after this many seconds.
    LIVENESS_TIMEOUT_SECONDS: int = _env_int("LIVENESS_TIMEOUT_SECONDS", 45)
    #: Head yaw (degrees) that counts as "turned".
    LIVENESS_YAW_THRESHOLD: float = _env_float("LIVENESS_YAW_THRESHOLD", 16.0)
    #: Head yaw (degrees) that counts as "facing the camera".
    LIVENESS_CENTER_YAW_MAX: float = _env_float("LIVENESS_CENTER_YAW_MAX", 10.0)
    #: Flip left/right if your webcam mirrors the image in hardware and the
    #: "turn left" / "turn right" challenges feel reversed.
    LIVENESS_INVERT_YAW: bool = _env_bool("LIVENESS_INVERT_YAW", False)
    #: Only used when the model pack provides no 3D pose (buffalo_sc). The
    #: nose-offset ratio is multiplied by this to get degree-like units.
    #: Measured against buffalo_l's true pose on a near-frontal face, 75.0
    #: over-reads small angles, which makes the turn challenge lenient. Raise
    #: LIVENESS_YAW_THRESHOLD to about 30 on buffalo_sc, or lower this scale,
    #: if you want the same strictness as buffalo_l.
    LIVENESS_KPS_YAW_SCALE: float = _env_float("LIVENESS_KPS_YAW_SCALE", 75.0)
    #: How many consecutive frames may fail a challenge before the whole
    #: attempt is abandoned (stops an attacker from grinding the check).
    LIVENESS_MAX_ATTEMPTS: int = _env_int("LIVENESS_MAX_ATTEMPTS", 40)

    # -- Privacy -----------------------------------------------------------
    #: When False (the default and the recommendation) no biometric IMAGE is
    #: ever written to disk -- only the mathematical embedding is stored.
    STORE_FACE_IMAGES: bool = _env_bool("STORE_FACE_IMAGES", False)
    #: Delete stored crops older than this many days (0 = keep forever).
    FACE_IMAGE_RETENTION_DAYS: int = _env_int("FACE_IMAGE_RETENTION_DAYS", 30)

    # -- Application metadata ---------------------------------------------
    APP_VERSION: str = os.environ.get("APP_VERSION", "0.1.0")
    APP_GIT_COMMIT: str = os.environ.get("APP_GIT_COMMIT", "unknown")
    APP_BUILD_TIME: str = os.environ.get("APP_BUILD_TIME", "unknown")
    APP_DEPLOYMENT_PLATFORM: str = os.environ.get("APP_DEPLOYMENT_PLATFORM", "local")

    # -- Misc --------------------------------------------------------------
    LOGIN_HISTORY_PAGE_SIZE: int = _env_int("LOGIN_HISTORY_PAGE_SIZE", 20)
    LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO").upper()
    #: Send X-Frame-Options / CSP etc.  Only turn off while debugging CSP.
    SECURITY_HEADERS_ENABLED: bool = _env_bool("SECURITY_HEADERS_ENABLED", True)
    #: Trust X-Forwarded-For / X-Forwarded-Proto from this many proxies.
    #: 0 = no proxy in front of the app.  Set to 1 behind a single nginx.
    TRUSTED_PROXY_COUNT: int = _env_int("TRUSTED_PROXY_COUNT", 0)

    DEBUG: bool = False
    TESTING: bool = False
    ENV_NAME: str = "base"


class DevelopmentConfig(BaseConfig):
    """Local development on http://127.0.0.1:5000."""

    ENV_NAME = "development"
    DEBUG = _env_bool("FLASK_DEBUG", True)
    #: http://localhost is a secure context for getUserMedia, so the camera
    #: works without TLS in development; secure cookies would not.
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)


class ProductionConfig(BaseConfig):
    """Behind HTTPS, run by a real WSGI server (waitress / gunicorn)."""

    ENV_NAME = "production"
    DEBUG = False
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", True)
    PREFERRED_URL_SCHEME = "https"


class TestingConfig(BaseConfig):
    """Used by pytest.  No PostgreSQL, no InsightFace, no rate limiting."""

    ENV_NAME = "testing"
    TESTING = True
    DEBUG = False
    SECRET_KEY = "testing-secret-key-not-used-anywhere-else"
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", "sqlite:///:memory:")
    SQLALCHEMY_ENGINE_OPTIONS: dict[str, Any] = {}
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    FACE_EAGER_LOAD = False
    READINESS_REQUIRE_FACE_MODEL = False
    LIVENESS_ENABLED = False
    STORE_FACE_IMAGES = False
    SECURITY_HEADERS_ENABLED = True


_CONFIGS: dict[str, Type[BaseConfig]] = {
    "development": DevelopmentConfig,
    "dev": DevelopmentConfig,
    "production": ProductionConfig,
    "prod": ProductionConfig,
    "testing": TestingConfig,
    "test": TestingConfig,
}


def get_config(name: str | None = None) -> Type[BaseConfig]:
    """Return the configuration class for *name* (or ``$FLASK_ENV``)."""
    key = (name or os.environ.get("FLASK_ENV") or "development").strip().lower()
    return _CONFIGS.get(key, DevelopmentConfig)
