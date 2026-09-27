"""Credential-free HTTPS synthetic checks; output only fixed aggregate verdicts."""

import argparse
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import ipaddress
import json
import os
import socket
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlencode
from urllib.request import (
    Request,
    build_opener,
    HTTPCookieProcessor,
    HTTPRedirectHandler,
)


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LoginForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = set()
        self.csrf = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input":
            self.fields.add(attrs.get("name"))
            if attrs.get("name") == "csrf_token":
                self.csrf = attrs.get("value")


def validate_target(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.port not in {None, 443}
    ):
        raise ValueError("A public HTTPS origin without credentials is required")
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(
        not ipaddress.ip_address(address[4][0]).is_global for address in addresses
    ):
        raise ValueError("A public HTTPS origin without credentials is required")
    return url.rstrip("/")


class HttpClient:
    def __init__(self, origin, timeout=10):
        self.origin = validate_target(origin)
        self.timeout = timeout
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()), NoRedirects())

    def request(self, method, path, *, data=None, headers=None):
        body = urlencode(data).encode() if data is not None else None
        request = Request(
            self.origin + path,
            data=body,
            method=method,
            headers={"User-Agent": "FaceLogin-Synthetic/1.0", **(headers or {})},
        )
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except HTTPError as error:
            response = error
        with response:
            payload = response.read(262145)
            if len(payload) > 262144:
                raise ValueError("Oversized response")
            return response.status, response.headers, payload


def run_checks(client):
    results = []
    form = LoginForm()

    def check(name, operation):
        started = time.perf_counter()
        try:
            passed = bool(operation())
        except Exception:
            passed = False
        results.append(
            {
                "check": name,
                "passed": passed,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        )

    def login_page():
        status, headers, body = client.request("GET", "/login")
        form.feed(body.decode("utf-8"))
        return (
            status == 200
            and bool(form.csrf)
            and {"username", "password"} <= form.fields
            and b"btn-passkey-login" in body
        )

    def privacy_page():
        status, _, body = client.request("GET", "/privacy")
        return status == 200 and b"privacy" in body.lower()

    def live():
        status, headers, body = client.request("GET", "/api/live")
        return (
            status == 200
            and json.loads(body) == {"status": "alive"}
            and "no-store" in headers.get("Cache-Control", "")
        )

    def ready():
        status, _, body = client.request("GET", "/api/ready")
        return status == 200 and json.loads(body) == {"status": "ready"}

    def csrf_rejection():
        # Passkey options is anonymous and never authenticates/writes accounts,
        # even if CSRF is accidentally disabled. Do not POST password login.
        status, _, body = client.request(
            "POST",
            "/api/passkey/login/options",
            data={},
            headers={"Accept": "application/json"},
        )
        payload = json.loads(body)
        return status == 400 and payload.get("code") == "csrf_error"

    def anonymous_denial():
        status, _, body = client.request(
            "GET", "/api/face/status", headers={"Accept": "application/json"}
        )
        return status == 401 and json.loads(body).get("code") == "unauthorized"

    def passkey_options():
        if not form.csrf:
            return False
        status, _, body = client.request(
            "POST",
            "/api/passkey/login/options",
            data={},
            headers={"X-CSRFToken": form.csrf, "Accept": "application/json"},
        )
        payload = json.loads(body)
        options = payload.get("options", {})
        return (
            status == 200
            and payload.get("success") is True
            and bool(options.get("challenge"))
            and options.get("userVerification") == "required"
        )

    def face_page():
        status, _, body = client.request("GET", "/face/login")
        return (status == 200 and b"face_login.js" in body) or (
            status == 503
            and b"Face sign-in is temporarily disabled" in body
            and b"face_login.js" not in body
        )

    for name, operation in (
        ("login_page", login_page),
        ("privacy_page", privacy_page),
        ("liveness", live),
        ("readiness", ready),
        ("csrf_rejection", csrf_rejection),
        ("anonymous_access_denied", anonymous_denial),
        ("passkey_challenge", passkey_options),
        ("face_page", face_page),
    ):
        check(name, operation)
    return {
        "event": "synthetic.production.completed",
        "passed": all(item["passed"] for item in results),
        "checks": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SYNTHETIC_BASE_URL", ""))
    args = parser.parse_args()
    try:
        report = run_checks(HttpClient(args.url))
    except Exception:
        print(
            json.dumps(
                {"event": "synthetic.production.configuration_failed", "passed": False}
            )
        )
        return 2
    print(json.dumps(report, separators=(",", ":")))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
