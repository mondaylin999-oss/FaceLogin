def register_blueprints(app):
    from routes.auth import bp as auth_bp
    from routes.dashboard import bp as dashboard_bp
    from routes.face import bp as face_bp
    from routes.school_enrollment import bp as school_enrollment_bp
    from routes.school_attendance import bp as school_attendance_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(face_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(school_enrollment_bp)
    app.register_blueprint(school_attendance_bp)

    try:
        from routes.passkey import bp as passkey_bp
    except ModuleNotFoundError:
        app.logger.warning(
            "Passkey routes disabled because the optional 'webauthn' package is not installed."
        )
        return

    app.register_blueprint(passkey_bp)
