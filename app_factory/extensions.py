from extensions import csrf, db, limiter, login_manager, migrate


def init_extensions(app):
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    import models  # noqa: F401
    from models.user import User

    @login_manager.user_loader
    def load_user(user_id: str):  # pragma: no cover - exercised via the client
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @login_manager.unauthorized_handler
    def unauthorized():
        """JSON for the API, a redirect for pages."""
        if _wants_json():
            from flask import jsonify

            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Please sign in first.",
                        "code": "unauthorized",
                    }
                ),
                401,
            )
        from flask import flash, redirect, request, url_for

        flash("Please sign in to continue.", "warning")
        return redirect(url_for("auth.login", next=request.path))

    from utils.security import register_security_headers

    register_security_headers(app)


def _wants_json():
    from flask import request

    if request.path.startswith("/api/"):
        return True
    if request.is_json:
        return True
    accept = request.accept_mimetypes
    return accept.best == "application/json" and not accept.accept_html
