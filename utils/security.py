"""Security helpers: request metadata, security headers, safe redirects.

Nothing in this module ever touches a password, a password hash or a face
embedding.
"""

from __future__ import annotations

import secrets
from typing import Iterable
from urllib.parse import urljoin, urlparse

from flask import Flask, Request, Response, has_request_context, request

#: Sent on every response when SECURITY_HEADERS_ENABLED is on.
BASE_SECURITY_HEADERS = {
    # Stop the browser from guessing a different content type than we sent.
    "X-Content-Type-Options": "nosniff",
    # This app must never be framed -- clickjacking a login form is the classic
    # attack, and it is doubly bad when a webcam is involved.
    "X-Frame-Options": "DENY",
    # Do not leak the URL of an authenticated page to third parties.
    "Referrer-Policy": "strict-origin-when-cross-origin",
    # Only this page may use the camera; nothing may use the microphone,
    # geolocation, or the payment API.
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
}

#: Content-Security-Policy.  'self' everywhere plus:
#:   * ``blob:`` in img-src / media-src -- the webcam preview and the canvas
#:     snapshot are blob/data URLs;
#:   * a per-response nonce for the small inline bootstrap scripts in the
#:     templates.  No CDN is used, so no third-party origin is allowed.
CSP_TEMPLATE = (
    "default-src 'self'; "
    "script-src 'self' 'nonce-{nonce}'; "
    "style-src 'self'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "object-src 'none'"
)


def generate_csp_nonce() -> str:
    """A fresh nonce for the current response."""
    return secrets.token_urlsafe(16)


def client_ip(req: Request | None = None) -> str | None:
    """Best-effort client IP.

    ``ProxyFix`` (configured in :func:`app.create_app` when
    ``TRUSTED_PROXY_COUNT`` > 0) has already rewritten ``remote_addr`` from
    ``X-Forwarded-For`` when a trusted proxy is in front of the app.  We do not
    read the header ourselves, because an untrusted client can forge it.
    """
    req = req or request
    if not has_request_context():
        return None
    address = req.remote_addr
    if not address:
        return None
    return address[:64]


def client_user_agent(req: Request | None = None) -> str | None:
    """The User-Agent string, truncated to the column width."""
    req = req or request
    if not has_request_context():
        return None
    agent = req.headers.get("User-Agent")
    if not agent:
        return None
    return agent[:255]


def is_safe_redirect_target(
    target: str | None, allowed_hosts: Iterable[str] | None = None
) -> bool:
    """True when *target* is a local URL we may redirect to after login.

    Guards against the open-redirect classic ``/login?next=https://evil.example``.
    """
    if not target:
        return False
    if target.startswith("//") or "\\" in target:
        return False
    host_url = request.host_url
    test_url = urlparse(urljoin(host_url, target))
    if test_url.scheme not in ("http", "https"):
        return False
    hosts = {urlparse(host_url).netloc}
    if allowed_hosts:
        hosts.update(allowed_hosts)
    return test_url.netloc in hosts


def register_security_headers(app: Flask) -> None:
    """Attach the response hook that sets the security headers."""

    @app.after_request
    def _apply_headers(response: Response) -> Response:  # pragma: no cover - trivial
        if not app.config.get("SECURITY_HEADERS_ENABLED", True):
            return response

        for header, value in BASE_SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)

        nonce = getattr(request, "csp_nonce", None)
        if nonce:
            response.headers.setdefault(
                "Content-Security-Policy", CSP_TEMPLATE.format(nonce=nonce)
            )

        # HSTS only makes sense once the site is actually served over HTTPS.
        if app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

        # Authenticated pages must not sit in a shared cache.
        if response.mimetype == "text/html":
            response.headers.setdefault("Cache-Control", "no-store, max-age=0")
        return response
