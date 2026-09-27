#!/usr/bin/env python
"""
FaceLogin -- prove the HTTP API works against a running server.

Unlike the pytest suite (which uses an in-memory database and a fake camera),
this script talks to a real, running FaceLogin over HTTP.  It creates a
throw-away account, walks the routes a browser would hit, checks that
protected pages are protected, and then leaves the account behind so you can
delete it yourself if you want to.

    # terminal 1
    python app.py

    # terminal 2
    python verify/verify_api.py                       (defaults to :5000)
    python verify/verify_api.py http://127.0.0.1:8000

It does not touch the camera and does not enrol a face -- that part needs a
real webcam and a human; see verify/README.md for manual verification.
"""

from __future__ import annotations

import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from secrets import token_hex

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5000"

_jar = CookieJar()
_opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(_jar),
    urllib.request.HTTPRedirectHandler(),
)

_checks: list[tuple[bool, str]] = []


def check(ok: bool, title: str, detail: str = "") -> bool:
    _checks.append((ok, title))
    print(f"{'[ OK ]' if ok else '[FAIL]'}  {title}")
    if detail and not ok:
        print(f"         {detail}")
    return ok


def request(path: str, data: dict | None = None, follow: bool = False):
    """Return (status, body, final_url). Never raises on an HTTP error code."""
    url = BASE + path
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method="POST" if data else "GET")
    req.add_header("User-Agent", "FaceLogin-verify/1.0")

    opener = (
        _opener
        if follow
        else urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(_jar), _NoRedirect()
        )
    )
    try:
        with opener.open(req, timeout=15) as response:
            return (
                response.status,
                response.read().decode("utf-8", "ignore"),
                response.url,
            )
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "ignore"), url
    except urllib.error.URLError as error:
        print(f"\nCannot reach {BASE} -- is the server running?\n  {error.reason}")
        raise SystemExit(2)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    if not match:
        raise SystemExit("No CSRF token in the page -- is this really FaceLogin?")
    return match.group(1)


def main() -> int:
    print("=" * 72)
    print(f"  FaceLogin -- API check against {BASE}")
    print("=" * 72)
    print()

    username = f"verify_{token_hex(4)}"
    password = "Verify!Pass9"

    status, html, _ = request("/login")
    check(status == 200, "GET /login returns the sign-in page")
    check("Sign in with face" in html, "The sign-in page offers face sign-in")

    status, _, _ = request("/face/login")
    check(status == 200, "GET /face/login returns the camera page")

    status, _, _ = request("/privacy")
    check(status == 200, "GET /privacy is readable without an account")

    status, _, _ = request("/dashboard")
    check(status in (301, 302), "GET /dashboard redirects anonymous visitors")

    status, body, _ = request("/api/face/status")
    check(status == 401, "GET /api/face/status returns 401 JSON, not a redirect")
    check(
        '"success": false'
        in body.replace(" ", "").replace('"success":false', '"success": false')
        or '"success":false' in body.replace(" ", ""),
        "The 401 body is a JSON envelope",
    )

    status, register_page, _ = request("/register")
    token = csrf_from(register_page)

    status, _, _ = request(
        "/register",
        {
            "username": username,
            "password": "short",
            "confirm_password": "short",
            "csrf_token": token,
        },
    )
    check(status == 400, "A weak password is rejected")

    token = csrf_from(request("/register")[1])
    status, _, _ = request(
        "/register",
        {
            "username": username,
            "password": password,
            "confirm_password": password,
            "csrf_token": token,
        },
    )
    check(status in (301, 302), f"Registered {username!r} and was redirected")

    status, html, _ = request("/dashboard")
    check(status == 200, "GET /dashboard works once signed in")
    check(username in html, "The dashboard greets the new user by name")

    status, html, _ = request("/login-history")
    check(status == 200, "GET /login-history works")
    check("Login history" in html, "The history page rendered")

    status, html, _ = request("/profile")
    check(status == 200, "GET /profile works")

    check(
        "face_encoding" not in html and "face_embedding" not in html,
        "No embedding column name is leaked into the profile page",
    )

    token = csrf_from(html)
    status, _, _ = request("/logout", {"csrf_token": token})
    check(status in (301, 302), "POST /logout signs out")

    status, _, _ = request("/dashboard")
    check(status in (301, 302), "The dashboard is protected again after signing out")

    token = csrf_from(request("/login")[1])
    status, _, _ = request(
        "/login", {"username": username, "password": "Wr0ngPass!", "csrf_token": token}
    )
    check(status == 401, "A wrong password is refused")

    token = csrf_from(request("/login")[1])
    status, _, _ = request(
        "/login", {"username": username, "password": password, "csrf_token": token}
    )
    check(status in (301, 302), "The correct password signs in")

    status, html, _ = request("/login-history")
    check("Password" in html, "The sign-ins were recorded in the history")

    print()
    failures = [title for ok, title in _checks if not ok]
    print("=" * 72)
    print(f"  {len(_checks) - len(failures)}/{len(_checks)} checks passed")
    print("=" * 72)
    if failures:
        for title in failures:
            print(f"  - {title}")
        return 1
    print(f"\nA test account named {username!r} was left in the database.")
    print("Remove it with:  DELETE FROM users WHERE username = '" + username + "';")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
