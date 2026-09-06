"""
Flask extension singletons.

These objects are created here, unbound, and attached to the application inside
:func:`app.create_app`.  Keeping them in their own module is what lets models,
routes and services import ``db`` without importing the application (which
would be a circular import).
"""

from __future__ import annotations

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

#: The SQLAlchemy handle used by every model and service.
db = SQLAlchemy()

#: Alembic integration -- ``flask db migrate`` / ``flask db upgrade``.
migrate = Migrate()

#: Session management for logged-in users.
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "warning"
login_manager.session_protection = "strong"

#: CSRF protection for forms and state-changing AJAX requests.
csrf = CSRFProtect()

#: Brute-force protection.  Actual limits are applied per-route.
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[],
    headers_enabled=True,
)
