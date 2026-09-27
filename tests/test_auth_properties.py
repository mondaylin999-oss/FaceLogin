"""Generated authentication contracts with synthetic inputs and isolated state."""

from contextlib import contextmanager
import hashlib
import re
import string
from types import SimpleNamespace

from hypothesis import example, given, settings, strategies as st
import pytest
from sqlalchemy import text
from werkzeug.security import generate_password_hash

from extensions import db
from models.login_log import LoginLog
from models.session_record import SessionRecord
from models.user import User
from routes import passkey as passkey_routes
from services import auth_service, session_service
from utils import validators

PURE = settings(max_examples=200, derandomize=True, database=None, deadline=None)
HTTP = settings(
    max_examples=24,
    derandomize=True,
    database=None,
    deadline=None,
    report_multiple_bugs=False,
)
PASSWORD = "Str0ngPass!1"
ALNUM = string.ascii_letters + string.digits
ALLOWED = ALNUM + "._-"
UNICODE = st.text(max_size=512)
VALID_NAMES = (
    st.tuples(st.sampled_from(list(ALNUM)), st.text(ALLOWED, min_size=2, max_size=31))
    .map("".join)
    .filter(lambda name: name.lower() not in validators.RESERVED_USERNAMES)
)
JSON_SCALARS = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=256))
BAD_CREDENTIAL = st.one_of(JSON_SCALARS, st.lists(JSON_SCALARS, max_size=4))


class AuthPropertyViolation(AssertionError):
    """Only a documented safety invariant may be an expected failure."""


def require_safe(condition, message):
    if not condition:
        raise AuthPropertyViolation(message)


def username_policy(value):
    candidate = (value or "").strip()
    return bool(
        candidate
        and 3 <= len(candidate) <= 32
        and candidate[0] in ALNUM
        and all(character in ALLOWED for character in candidate)
        and candidate.lower() not in validators.RESERVED_USERNAMES
    )


@contextmanager
def clean_client(app):
    """Reset only the isolated fixture database and create a new cookie jar."""
    if not app.testing:
        raise RuntimeError("Property tests require the testing application")
    if db.engine.dialect.name == "postgresql":
        actual = db.session.execute(text("SELECT current_schema()")).scalar_one()
        if actual != app.config.get("POSTGRES_TEST_SCHEMA") or not actual.startswith(
            "facelogin_pytest_"
        ):
            raise RuntimeError("Refusing to reset a non-isolated PostgreSQL database")
    elif db.engine.dialect.name != "sqlite" or db.engine.url.database != ":memory:":
        raise RuntimeError(
            "Property tests require an in-memory or isolated fixture database"
        )
    db.session.rollback()
    for table in reversed(db.metadata.sorted_tables):
        db.session.execute(table.delete())
    db.session.commit()
    db.session.expunge_all()
    try:
        with app.app_context():
            yield app.test_client()
    finally:
        db.session.rollback()


def assert_anonymous(client):
    with client.session_transaction() as cookie:
        assert "_user_id" not in cookie
    assert User.query.count() == 0
    assert SessionRecord.query.count() == 0
    assert LoginLog.query.filter_by(success=True).count() == 0


@PURE
@example(value="ဗမာ")
@example(value="a\x00bc")
@example(value="аlice")  # Cyrillic a is not ASCII a.
@example(value="e\u0301moji")
@example(value="a" * 4096)
@given(value=st.one_of(st.none(), UNICODE))
def test_username_validation_matches_explicit_ascii_policy(value):
    accepted, message = validators.validate_username(value)
    assert accepted is username_policy(value)
    assert isinstance(message, str)
    assert bool(message) is not accepted


@PURE
@given(value=UNICODE)
def test_username_normalization_is_trim_only_and_idempotent(value):
    clean = validators.normalise_username(value)
    assert clean == value.strip()
    assert validators.normalise_username(clean) == clean
    assert validators.validate_username(clean) == validators.validate_username(value)


@PURE
@given(name=VALID_NAMES, whitespace=st.sampled_from(["", " ", "\t", "\r\n", "\u2003"]))
def test_valid_usernames_remain_valid_under_outer_whitespace_and_case(name, whitespace):
    assert validators.validate_username(whitespace + name + whitespace)[0]
    assert validators.validate_username(name.swapcase())[0]


@PURE
@example(password="Abcd123456")
@example(password="Abcd" * 32)
@example(password="Abcd" * 32 + "x")
@example(password=" password123 ")
@given(password=st.one_of(st.none(), st.text(max_size=256)))
def test_password_policy_boundaries_and_unicode(password):
    # Pytest's existing breach-check guard prevents network calls. This asserts
    # local policy only, not the behavior or contents of an external breach list.
    expected = bool(
        password
        and 10 <= len(password) <= 128
        and password == password.strip()
        and password.lower() not in validators.COMMON_PASSWORDS
        and len(set(password)) >= 4
    )
    assert validators.validate_password(password)[0] is expected


@PURE
@given(password=UNICODE, confirmation=st.one_of(st.none(), UNICODE))
def test_confirmation_requires_nonempty_exact_equality(password, confirmation):
    assert validators.validate_password_confirmation(password, confirmation)[0] is bool(
        confirmation and password == confirmation
    )


@PURE
@given(name=UNICODE, password=UNICODE, confirmation=UNICODE)
def test_registration_never_bypasses_a_failed_component(name, password, confirmation):
    results = [
        validators.validate_username(name),
        validators.validate_password(password, name),
        validators.validate_password_confirmation(password, confirmation),
    ]
    expected = next((result for result in results if not result[0]), (True, ""))
    assert validators.validate_registration(name, password, confirmation) == expected


@PURE
@given(token=UNICODE)
def test_token_hash_is_exact_utf8_sha256_not_normalized(token):
    digest = session_service._token_hash(token)
    assert digest == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_invalid_registration_inputs_never_create_accounts(app):
    @HTTP
    @example(name="a\x00bc")
    @example(name="a" * 4096)
    @example(name="ဗမာ")
    @example(name="<script>alert(1)</script>")
    @given(name=UNICODE.filter(lambda name: not username_policy(name)))
    def check(name):
        with clean_client(app) as client:
            response = client.post(
                "/register",
                data={
                    "username": name,
                    "password": PASSWORD,
                    "confirm_password": PASSWORD,
                },
            )
            assert response.status_code == 400
            assert b"Traceback" not in response.data
            assert PASSWORD.encode() not in response.data
            assert_anonymous(client)

    check()


def test_valid_generated_accounts_normalize_lookup_and_reject_duplicates(app):
    password_hash = generate_password_hash(PASSWORD, method="pbkdf2:sha256:600000")

    @settings(HTTP, max_examples=12)
    @given(name=VALID_NAMES)
    def check(name):
        with clean_client(app):
            # Seed a production-format hash without repeated hash creation.
            # Registration success remains covered by route tests.
            user = User(username=name, password_hash=password_hash, is_active=True)
            db.session.add(user)
            db.session.commit()
            assert (
                auth_service.find_by_username(" " + name.swapcase() + " ").id == user.id
            )
            duplicate = auth_service.register_user(name.swapcase(), PASSWORD, PASSWORD)
            assert not duplicate.ok and duplicate.code == "duplicate_username"
            assert User.query.count() == 1

    check()


def test_unknown_generated_usernames_fail_without_account_creation(app):
    @settings(HTTP, max_examples=12)
    @given(suffix=st.text(ALLOWED + "';= ", max_size=256))
    def check(suffix):
        with clean_client(app) as client:
            response = client.post(
                "/login", data={"username": "absent-" + suffix, "password": PASSWORD}
            )
            assert response.status_code == 401
            assert b"Incorrect username or password" in response.data
            assert b"Traceback" not in response.data
            assert_anonymous(client)

    check()


def test_external_redirect_targets_are_blocked_in_request_context(app):
    @HTTP
    @given(
        prefix=st.sampled_from(["https://", "http://", "//", "/\\"]),
        tail=st.text(ALLOWED, max_size=64),
    )
    def check(prefix, tail):
        with app.test_request_context("/login"):
            assert (
                auth_service.resolve_after_login_target(
                    prefix + "external.invalid/" + tail
                )
                == "/dashboard"
            )

    check()


def test_unknown_and_nonstring_token_lookup_is_empty(app):
    @HTTP
    @given(
        token=st.one_of(
            st.none(),
            st.booleans(),
            st.integers(),
            st.lists(JSON_SCALARS, max_size=4),
            st.dictionaries(st.text(max_size=8), JSON_SCALARS, max_size=3),
            UNICODE,
        )
    )
    def check(token):
        with clean_client(app), app.test_request_context("/login"):
            from flask import session

            session[session_service.SESSION_TOKEN_KEY] = token
            assert session_service.current_session_record() is None

    check()


def test_tampered_signed_cookies_cannot_authenticate(app):
    password_hash = generate_password_hash(PASSWORD, method="pbkdf2:sha256:600000")

    @settings(HTTP, max_examples=12)
    @given(
        suffix=st.text(
            string.ascii_letters + string.digits + "_-", min_size=1, max_size=64
        )
    )
    def check(suffix):
        with clean_client(app) as client:
            user = User(
                username="cookie-baseline", password_hash=password_hash, is_active=True
            )
            db.session.add(user)
            db.session.commit()
            baseline = app.test_client()
            # Fresh app contexts prevent Flask-Login's g cache leaking between
            # independent browsers under the long-lived pytest app fixture.
            with app.app_context():
                assert (
                    baseline.post(
                        "/login", data={"username": user.username, "password": PASSWORD}
                    ).status_code
                    == 302
                )
            with app.app_context():
                assert baseline.get("/dashboard").status_code == 200
            signed = baseline.get_cookie(app.config["SESSION_COOKIE_NAME"]).value
            client.set_cookie(app.config["SESSION_COOKIE_NAME"], signed + suffix)
            with app.app_context():
                assert client.get("/dashboard").status_code == 302
            with client.session_transaction() as cookie:
                assert "_user_id" not in cookie
            assert User.query.count() == 1
            assert SessionRecord.query.count() == 1
            assert LoginLog.query.filter_by(success=True).count() == 1

    check()


def test_generated_csrf_signature_mutations_are_rejected(app):
    app.config["WTF_CSRF_ENABLED"] = True

    @HTTP
    @given(
        suffix=st.text(
            string.ascii_letters + string.digits + "_-", min_size=1, max_size=32
        )
    )
    def check(suffix):
        with clean_client(app) as client:
            page = client.get("/login").get_data(as_text=True)
            token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
            response = client.post(
                "/api/passkey/login/options",
                json={},
                headers={"X-CSRFToken": token + suffix},
            )
            assert response.status_code == 400
            assert response.get_json()["code"] == "csrf_error"
            assert_anonymous(client)

    check()


def test_malformed_credential_values_fail_safely_and_consume_challenge(app):
    @HTTP
    @given(credential=BAD_CREDENTIAL)
    def check(credential):
        with clean_client(app) as client:
            assert client.post("/api/passkey/login/options", json={}).status_code == 200
            response = client.post(
                "/api/passkey/login/complete", json={"credential": credential}
            )
            assert (
                response.status_code == 400
                and response.get_json()["code"] == "missing_credential"
            )
            replay = client.post(
                "/api/passkey/login/complete", json={"credential": credential}
            )
            assert (
                replay.status_code == 400
                and replay.get_json()["code"] == "expired_challenge"
            )
            assert_anonymous(client)

    check()


def test_malformed_credential_ids_never_authenticate(app):
    @HTTP
    @example(identifier="A" * 4096)
    @example(identifier="***")
    @given(identifier=st.one_of(BAD_CREDENTIAL, UNICODE))
    def check(identifier):
        with clean_client(app) as client:
            assert client.post("/api/passkey/login/options", json={}).status_code == 200
            response = client.post(
                "/api/passkey/login/complete",
                json={"credential": {"rawId": identifier}},
            )
            assert response.status_code in {400, 401}
            assert response.get_json()["code"] in {"invalid_passkey", "unknown_passkey"}
            assert_anonymous(client)

    check()


@pytest.mark.xfail(
    strict=True,
    raises=AuthPropertyViolation,
    reason="AUTH-PROP-01: non-object JSON causes HTTP 500",
)
def test_generated_nonobject_json_roots_are_rejected_without_server_error(app):
    malformed = st.one_of(
        st.just(True),
        st.integers(min_value=1),
        st.text(min_size=1, max_size=128),
        st.lists(JSON_SCALARS, min_size=1, max_size=4),
    )

    @HTTP
    @given(payload=malformed)
    def check(payload):
        with clean_client(app) as client:
            response = client.post("/api/passkey/login/options", json=payload)
            assert_anonymous(client)
            require_safe(
                response.status_code == 400,
                "Non-object JSON must be a client error, not a server error",
            )

    check()


@pytest.mark.xfail(
    strict=True,
    raises=AuthPropertyViolation,
    reason="AUTH-PROP-02: wrong-type redirect causes HTTP 500",
)
def test_generated_wrong_type_redirects_are_rejected_without_server_error(app):
    malformed = st.one_of(
        st.just(True),
        st.integers(min_value=1),
        st.lists(JSON_SCALARS, min_size=1, max_size=4),
    )

    @HTTP
    @given(target=malformed)
    def check(target):
        with clean_client(app) as client:
            response = client.post("/api/passkey/login/options", json={"next": target})
            assert_anonymous(client)
            require_safe(
                response.status_code == 400,
                "A wrong-type redirect must be rejected safely",
            )

    check()


@pytest.mark.xfail(
    strict=True,
    raises=AuthPropertyViolation,
    reason="AUTH-PROP-03: malformed timestamp crashes or bypasses expiry",
)
def test_malformed_ceremony_timestamps_are_rejected_safely(app, monkeypatch):
    monkeypatch.setattr(passkey_routes, "time", SimpleNamespace(time=lambda: 1000.0))
    malformed = st.one_of(
        st.text(string.ascii_letters, min_size=1, max_size=20),
        st.none(),
        st.lists(st.integers(), max_size=2),
        st.sampled_from([float("nan"), float("inf")]),
    )

    @HTTP
    @given(timestamp=malformed)
    def check(timestamp):
        with clean_client(app) as client:
            with client.session_transaction() as cookie:
                cookie["passkey_authentication"] = {
                    "challenge": "AQID",
                    "issued_at": timestamp,
                    "rp_id": "localhost",
                }
            response = client.post(
                "/api/passkey/login/complete", json={"credential": None}
            )
            assert_anonymous(client)
            require_safe(
                response.status_code == 400
                and response.get_json()["code"]
                in {"invalid_challenge", "expired_challenge"},
                "Malformed timestamp must not crash or bypass expiry validation",
            )

    check()
