from threading import Event, Thread, Lock
from types import SimpleNamespace

import pytest
from werkzeug.test import EnvironBuilder

from app_factory.shutdown import (
    ShutdownController,
    TrackedResponse,
    close_database_pools,
)


def test_shutdown_rejects_new_work_and_readiness(app, client, monkeypatch):
    from services.health_service import is_application_ready

    controller = app.extensions["facelogin.shutdown"]
    controller.begin_shutdown()
    assert is_application_ready(app) is False
    response = client.get("/api/live")
    assert response.status_code == 503
    assert response.get_json() == {"status": "shutting_down"}
    assert response.headers["Cache-Control"] == "no-store"
    assert controller.active == 0


def test_admitted_request_finishes_during_shutdown(app):
    admitted, release = Event(), Event()

    @app.get("/test-inflight")
    def inflight():
        admitted.set()
        assert release.wait(3)
        return "finished"

    responses = []
    worker = Thread(
        target=lambda: responses.append(app.test_client().get("/test-inflight"))
    )
    worker.start()
    try:
        assert admitted.wait(3)
        controller = app.extensions["facelogin.shutdown"]
        controller.begin_shutdown()
        assert controller.wait(0.01) is False
        release.set()
        worker.join(3)
        assert not worker.is_alive()
        assert responses[0].get_data(as_text=True) == "finished"
        assert controller.wait(1) is True
    finally:
        release.set()
        worker.join(3)


def test_streaming_is_tracked_until_closed(app):
    from flask import Response

    @app.get("/test-stream")
    def stream():
        return Response(iter([b"first", b"second"]))

    controller = app.extensions["facelogin.shutdown"]
    iterable = app.wsgi_app(
        EnvironBuilder(path="/test-stream").get_environ(),
        lambda status, headers, exc_info=None: None,
    )
    assert controller.active == 1
    controller.begin_shutdown()
    assert next(iterable) == b"first"
    assert controller.wait(0) is False
    iterable.close()
    iterable.close()
    assert controller.active == 0


@pytest.mark.parametrize("consume", [False, True])
def test_iterator_errors_and_close_release_once(consume):
    controller = ShutdownController()
    assert controller.enter()

    class Body:
        closed = False

        def __iter__(self):
            return self

        def __next__(self):
            raise RuntimeError("stream failed")

        def close(self):
            self.closed = True

    body = Body()
    response = TrackedResponse(body, controller)
    if consume:
        with pytest.raises(RuntimeError):
            next(response)
    response.close()
    assert body.closed
    assert controller.active == 0


def test_database_pool_cleanup(app, monkeypatch):
    from extensions import db

    calls = []
    monkeypatch.setattr(db.engine, "dispose", lambda: calls.append("disposed"))
    close_database_pools(app)
    assert calls == ["disposed"]


@pytest.mark.parametrize("pending", [False, True])
def test_server_shutdown_drain_deadline_and_cleanup(app, monkeypatch, pending):
    import serve

    calls = []
    controller = app.extensions["facelogin.shutdown"]
    if pending:
        controller.enter()
    dispatcher = SimpleNamespace(
        lock=Lock(),
        queue=[],
        shutdown=lambda **kwargs: calls.append(("dispatcher", kwargs)),
    )
    server = SimpleNamespace(
        accepting=True, _map={}, active_channels={}, task_dispatcher=dispatcher
    )
    monkeypatch.setattr(serve.wasyncore, "loop", lambda **kwargs: None)
    monkeypatch.setattr(
        serve.wasyncore, "close_all", lambda mapping: calls.append("sockets")
    )
    monkeypatch.setattr(
        serve, "close_database_pools", lambda app: calls.append("database")
    )
    monkeypatch.setattr(serve.logging, "shutdown", lambda: calls.append("logs"))
    serve.shutdown_server(app, server, 0.01)
    assert controller.draining
    assert not server.accepting
    assert calls == [
        ("dispatcher", {"cancel_pending": True, "timeout": 0}),
        "sockets",
        "database",
        "logs",
    ]
    if pending:
        controller.leave()


def test_app_creation_does_not_install_signals(monkeypatch):
    import signal
    from app import create_app

    monkeypatch.setattr(
        signal,
        "signal",
        lambda *args: pytest.fail("Factory installed a process signal handler"),
    )
    create_app("testing")


def test_cleanup_failure_still_closes_sockets_database_and_logs(app, monkeypatch):
    import serve

    calls = []

    def fail(**kwargs):
        raise RuntimeError("dispatcher unavailable")

    server = SimpleNamespace(
        accepting=True,
        _map={},
        active_channels={},
        task_dispatcher=SimpleNamespace(lock=Lock(), queue=[], shutdown=fail),
    )
    monkeypatch.setattr(serve.wasyncore, "loop", lambda **kwargs: None)
    monkeypatch.setattr(
        serve.wasyncore, "close_all", lambda mapping: calls.append("sockets")
    )
    monkeypatch.setattr(
        serve, "close_database_pools", lambda app: calls.append("database")
    )
    monkeypatch.setattr(serve.logging, "shutdown", lambda: calls.append("logs"))
    with pytest.raises(RuntimeError):
        serve.shutdown_server(app, server, 0.01)
    assert calls == ["sockets", "database", "logs"]


def test_launcher_handles_and_restores_termination_signals(app, monkeypatch):
    import app as app_module
    import serve

    handlers, calls = {}, []
    originals = {serve.signal.SIGTERM: object(), serve.signal.SIGINT: object()}

    def install(signum, handler):
        previous = handlers.get(signum, originals[signum])
        handlers[signum] = handler
        return previous

    def loop(**kwargs):
        handlers[serve.signal.SIGTERM](serve.signal.SIGTERM, None)
        assert not calls  # Handler only sets the event; no cleanup inside it.

    monkeypatch.setattr(app_module, "create_app", lambda *args: app)
    monkeypatch.setattr(
        serve, "create_server", lambda *args, **kwargs: SimpleNamespace(_map={})
    )
    monkeypatch.setattr(serve.signal, "signal", install)
    monkeypatch.setattr(serve.wasyncore, "loop", loop)
    monkeypatch.setattr(
        serve, "shutdown_server", lambda app, server, timeout: calls.append(timeout)
    )
    monkeypatch.setenv("SHUTDOWN_GRACE_SECONDS", "20")
    serve.main()
    assert calls == [20]
    assert handlers == originals


def test_real_waitress_flushes_admitted_response(app, monkeypatch):
    import http.client
    import serve
    from waitress import create_server, wasyncore

    admitted, release, stop_pump = Event(), Event(), Event()
    results, errors = [], []

    @app.get("/socket-inflight")
    def inflight():
        admitted.set()
        assert release.wait(3)
        return "complete-response"

    server = create_server(app, host="127.0.0.1", port=0)
    port = server.socket.getsockname()[1]
    monkeypatch.setattr(serve.logging, "shutdown", lambda: None)

    def pump():
        while not stop_pump.is_set():
            wasyncore.loop(timeout=0.01, map=server._map, count=1)

    def fetch():
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("GET", "/socket-inflight")
            response = connection.getresponse()
            results.append((response.status, response.read()))
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    controller = app.extensions["facelogin.shutdown"]

    def finish_after_shutdown():
        with controller.condition:
            controller.condition.wait_for(lambda: controller.draining, timeout=3)
        release.set()

    io_thread, client_thread = Thread(target=pump), Thread(target=fetch)
    finisher = Thread(target=finish_after_shutdown)
    io_thread.start()
    client_thread.start()
    try:
        assert admitted.wait(3)
        stop_pump.set()
        io_thread.join(3)
        assert not io_thread.is_alive()
        finisher.start()
        serve.shutdown_server(app, server, 2)
        client_thread.join(3)
        finisher.join(3)
        assert not errors
        assert results == [(200, b"complete-response")]
        assert controller.active == 0
        assert not server._map
    finally:
        release.set()
        stop_pump.set()
        io_thread.join(3)
        client_thread.join(3)
        if finisher.ident is not None:
            finisher.join(3)
        server.task_dispatcher.shutdown(timeout=0)
        wasyncore.close_all(server._map)
