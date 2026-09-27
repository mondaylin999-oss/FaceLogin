"""Server-neutral request admission and drain tracking, including streaming."""

from threading import Condition
from time import monotonic


class ShutdownController:
    def __init__(self):
        self.condition = Condition()
        self.draining = False
        self.active = 0

    def begin_shutdown(self):
        with self.condition:
            self.draining = True
            self.condition.notify_all()

    def enter(self):
        with self.condition:
            if self.draining:
                return False
            self.active += 1
            return True

    def leave(self):
        with self.condition:
            self.active -= 1
            self.condition.notify_all()

    def wait(self, timeout):
        deadline = monotonic() + max(0, timeout)
        with self.condition:
            while self.active:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return False
                self.condition.wait(remaining)
            return True


class TrackedResponse:
    def __init__(self, iterable, controller):
        self.iterable = iterable
        self.iterator = iter(iterable)
        self.controller = controller
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        try:
            return next(self.iterator)
        except BaseException:
            self.close()
            raise

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                close = getattr(self.iterable, "close", None)
                if close:
                    close()
            finally:
                self.controller.leave()


def configure_shutdown(app):
    controller = ShutdownController()
    app.extensions["facelogin.shutdown"] = controller
    original = app.wsgi_app

    def admission_gate(environ, start_response):
        if not controller.enter():
            body = b'{"status":"shutting_down"}'
            start_response(
                "503 Service Unavailable",
                [
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(body))),
                    ("Cache-Control", "no-store"),
                    ("Retry-After", "5"),
                ],
            )
            return [body]
        try:
            return TrackedResponse(original(environ, start_response), controller)
        except BaseException:
            controller.leave()
            raise

    app.wsgi_app = admission_gate


def close_database_pools(app):
    from extensions import db

    with app.app_context():
        db.session.remove()
        for engine in db.engines.values():
            # Dispose idle pooled connections; do not forcibly close checked-out
            # connections belonging to any request exceeding the drain deadline.
            engine.dispose()
