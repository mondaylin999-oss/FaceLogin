"""FaceLogin -- application factory and entry point.

This module now stays intentionally thin: the real startup orchestration lives
in the app_factory package, while this file preserves the original import path
and the local development command.
"""

from __future__ import annotations

import os

from app_factory import create_app

__all__ = ["create_app"]


if __name__ == "__main__":
    app = create_app()
    host = os.environ.get("FLASK_RUN_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_RUN_PORT", "5000"))
    debug = bool(app.config.get("DEBUG")) and app.config["ENV_NAME"] != "production"
    print(
        f"\n  FaceLogin is running at  http://{host}:{port}\n  Press CTRL+C to stop.\n"
    )
    app.run(host=host, port=port, debug=debug, use_reloader=debug)
