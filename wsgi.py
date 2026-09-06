"""
WSGI entry point for production servers.

Windows (waitress)::

    set FLASK_ENV=production
    waitress-serve --listen=0.0.0.0:8000 wsgi:app

Linux (gunicorn)::

    FLASK_ENV=production gunicorn --bind 0.0.0.0:8000 --workers 2 wsgi:app

.. note::
   With more than one worker, put nginx in front with ``ip_hash`` (sticky
   sessions) or the liveness challenge state will not be found on the worker
   that handles the next frame.  README1.md, "Deploying with more than one
   worker", explains the options.
"""

from app import create_app

app = create_app("production")
