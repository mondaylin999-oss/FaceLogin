"""Flask blueprints.

``auth``      registration, password sign-in, sign-out
``face``      face enrolment and face sign-in (HTML pages + JSON API)
``dashboard`` the signed-in area: dashboard, history, profile, privacy
"""

from routes import auth, dashboard, face

__all__ = ["auth", "face", "dashboard"]
