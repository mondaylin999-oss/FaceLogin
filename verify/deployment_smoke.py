"""GET-only deployment smoke checks; never authenticate or expose response data."""

import argparse
import json
import os
import time

from verify.synthetic_production import HttpClient, LoginForm


def secure_headers(headers):
    csp = headers.get("Content-Security-Policy", "")
    directives = {}
    for part in csp.split(";"):
        tokens = part.strip().split()
        if not tokens:
            continue
        if tokens[0] in directives:
            return False
        directives[tokens[0]] = tokens[1:]
    hsts = headers.get("Strict-Transport-Security", "")
    return (
        headers.get("X-Content-Type-Options") == "nosniff"
        and headers.get("X-Frame-Options", "").upper() == "DENY"
        and directives.get("default-src") == ["'self'"]
        and directives.get("frame-ancestors") == ["'none'"]
        and "'self'" in directives.get("script-src", [])
        and "'unsafe-inline'" not in directives.get("script-src", [])
        and "'unsafe-eval'" not in directives.get("script-src", [])
        and headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        and "max-age=" in hsts
        and any(
            part.strip().startswith("max-age=")
            and part.strip().split("=", 1)[1].isdigit()
            and int(part.strip().split("=", 1)[1]) >= 31536000
            for part in hsts.split(";")
        )
        and "no-store"
        in {
            part.strip().lower() for part in headers.get("Cache-Control", "").split(",")
        }
    )


def run_checks(client):
    results = []
    pages = []
    face_mode = "unknown"

    def check(name, operation):
        start = time.perf_counter()
        try:
            passed = bool(operation())
        except Exception:
            passed = False
        results.append(
            {
                "check": name,
                "passed": passed,
                "latency_ms": round((time.perf_counter() - start) * 1000, 2),
            }
        )

    def probe(path, expected):
        status, headers, body = client.request("GET", path)
        return (
            status == 200
            and json.loads(body) == {"status": expected}
            and "no-store" in headers.get("Cache-Control", "")
        )

    def login():
        status, headers, body = client.request("GET", "/login")
        pages.append(headers)
        form = LoginForm()
        form.feed(body.decode("utf-8"))
        return (
            status == 200
            and bool(form.csrf)
            and {"username", "password"} <= form.fields
            and "text/html" in headers.get("Content-Type", "")
        )

    def face():
        nonlocal face_mode
        status, headers, body = client.request("GET", "/face/login")
        pages.append(headers)
        if status == 200 and b"face_login.js" in body and b'id="face-login"' in body:
            face_mode = "available"
        elif (
            status == 503
            and b"Face sign-in is temporarily disabled" in body
            and b"face_login.js" not in body
        ):
            face_mode = "disabled"
        return face_mode != "unknown" and "text/html" in headers.get("Content-Type", "")

    check("liveness", lambda: probe("/api/live", "alive"))
    # Readiness verifies DB connection, required tables/columns and SELECT rights
    # with LIMIT 0 server-side, without exposing credentials or user rows.
    check("readiness_database_access", lambda: probe("/api/ready", "ready"))
    check("login_page", login)
    check("face_page", face)
    check(
        "security_headers",
        lambda: len(pages) == 2 and all(secure_headers(headers) for headers in pages),
    )
    return {
        "event": "deployment.smoke.completed",
        "passed": all(item["passed"] for item in results),
        "face_mode": face_mode,
        "checks": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SMOKE_BASE_URL", ""))
    args = parser.parse_args()
    try:
        report = run_checks(HttpClient(args.url))
    except Exception:
        print(
            json.dumps(
                {"event": "deployment.smoke.configuration_failed", "passed": False}
            )
        )
        return 2
    print(json.dumps(report, separators=(",", ":")))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
