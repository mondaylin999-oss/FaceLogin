"""Managed Waitress entry point: python serve.py (SIGTERM/SIGINT aware)."""

import logging
import os
import signal
from threading import Event
from time import monotonic

from startup_errors import StartupFailure, report_startup_failure, startup_phase

with startup_phase("dependency"):
    from waitress import create_server, wasyncore
    from app_factory.shutdown import close_database_pools


def shutdown_server(app, server, timeout):
    controller = app.extensions["facelogin.shutdown"]
    controller.begin_shutdown()
    server.accepting = False
    deadline = monotonic() + timeout
    logger = logging.getLogger("facelogin.shutdown")
    logger.info(
        "Graceful shutdown started", extra={"event": "application.shutdown_started"}
    )
    drained = False
    try:
        while monotonic() < deadline:
            # Keep socket I/O alive so large/streaming responses can finish.
            wasyncore.loop(timeout=0.05, map=server._map, count=1)
            with server.task_dispatcher.lock:
                queued = bool(server.task_dispatcher.queue)
            channels = list(server.active_channels.values())
            if (
                controller.wait(0)
                and not queued
                and all(
                    not channel.requests and not channel.total_outbufs_len
                    for channel in channels
                )
            ):
                drained = True
                break
        logger.log(
            logging.INFO if drained else logging.WARNING,
            (
                "Shutdown drain finished"
                if drained
                else "Shutdown drain deadline exceeded"
            ),
            extra={
                "event": (
                    "application.shutdown_drained"
                    if drained
                    else "application.shutdown_timeout"
                )
            },
        )
    finally:
        # The full grace period was spent above; do not add Waitress's default
        # extra five-second wait after the configured deadline.
        try:
            server.task_dispatcher.shutdown(cancel_pending=True, timeout=0)
        finally:
            try:
                wasyncore.close_all(server._map)
            finally:
                try:
                    close_database_pools(app)
                    logger.info(
                        "Shutdown cleanup complete",
                        extra={"event": "application.shutdown_complete"},
                    )
                finally:
                    logging.shutdown()


def main():
    with startup_phase("dependency"):
        from app import create_app
    app = create_app("production")
    with startup_phase("configuration"):
        timeout = float(os.environ.get("SHUTDOWN_GRACE_SECONDS", "20"))
        if not 0 < timeout <= 300:
            raise ValueError("Invalid shutdown grace period")
        port = int(os.environ.get("PORT", "8000"))
        if not 0 <= port <= 65535:
            raise ValueError("Invalid listener port")
    with startup_phase("database"), app.app_context():
        from services.health_service import _database_ready

        if not _database_ready(app):
            failure = StartupFailure("database")
            report_startup_failure(failure)
            raise failure from None
    with startup_phase("configuration"):
        server = create_server(app, host=os.environ.get("HOST", "0.0.0.0"), port=port)
    stopping = Event()
    previous = {}

    def request_shutdown(signum, frame):
        # No DB operations, logging or waiting inside the signal handler.
        stopping.set()

    for signum in (signal.SIGTERM, signal.SIGINT):
        previous[signum] = signal.signal(signum, request_shutdown)
    try:
        while not stopping.is_set():
            wasyncore.loop(timeout=0.1, map=server._map, count=1)
    finally:
        try:
            shutdown_server(app, server, timeout)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)


if __name__ == "__main__":
    main()
