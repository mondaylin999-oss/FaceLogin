# Graceful shutdown (task 117)

Run the managed Waitress launcher with `python serve.py`. It reads `HOST`
(default `0.0.0.0`), `PORT` (default `8000`), and
`SHUTDOWN_GRACE_SECONDS` (default 20, greater than zero and at most 300).
Render now uses this launcher. Allow the hosting platform/service manager a
termination budget longer than the application's drain period plus cleanup.

SIGTERM and SIGINT handlers only set a stop event. The server loop then stops
accepting new connections and the application admission gate refuses new
requests, including requests on existing keep-alive connections, with a generic
HTTP 503 and Retry-After. Already admitted requests can finish. Active response
iterators are tracked until exhaustion or close, including streaming and error
paths. The socket I/O loop continues during draining to flush response buffers.
Readiness is false while draining; new liveness requests are also refused.

After draining or reaching the deadline, the launcher cancels remaining queued
tasks, closes sockets, removes the cleanup thread's database session, disposes
database pools, and flushes/closes logging handlers. Normal Flask request teardown
removes request-thread sessions. Pool disposal closes idle pooled connections;
it does not forcibly close connections still checked out by overdue requests.
Cleanup and timeout events use the structured logging pipeline.

The deadline is a bound on graceful draining, not a guarantee that every request
finishes. Overdue responses may be interrupted, and daemon worker threads do not
receive an application-level cancellation exception. Drivers/transactions must
have suitable timeouts. Forced termination (SIGKILL, power loss, host eviction)
cannot guarantee cleanup. Never rely on shutdown hooks for durable audit writes.

Importing the app/factory installs no signals, no background shutdown threads,
and no atexit callback. Other WSGI hosts retain ownership of their termination
behavior. `waitress-serve wsgi:app` does not use this managed drain sequence:
use `python serve.py` on Windows/Linux when these semantics are required.
For Gunicorn, use its native graceful worker termination and appropriate
graceful-timeout configuration; the managed Waitress signal handlers are not
installed there. Vercel/serverless termination remains controlled by the host.
