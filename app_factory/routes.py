def register_blueprints(app):
    from routes.auth import bp as auth_bp
    from routes.dashboard import bp as dashboard_bp
    from routes.face import bp as face_bp
    from routes.passkey import bp as passkey_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(face_bp)
    app.register_blueprint(passkey_bp)
    app.register_blueprint(dashboard_bp)
