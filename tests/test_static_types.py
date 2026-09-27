"""Prove the gradual type gate checks real APIs, rather than imported Any."""

from pathlib import Path

import pytest

mypy_api = pytest.importorskip(
    "mypy.api", reason="Install requirements-ci.txt for static contract tests"
)

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10, supported by the application.
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]

IMPORTS = """from models.user import User, PublicUserPayload
from models.login_log import LoginLog
from services.auth_service import register_user
from services.login_service import history_page, LoginStatistics
from services.domain_models import AuthResult, MatchResult
from app_factory.configuration import validate_app_config
from routes.auth import _handle_password_login
from utils.responses import ok
from utils.transactions import transactional
from config import _env_int
from flask import Flask
"""

VALID = """user = User()
user.username = 'typed-user'
entry = LoginLog()
entry.success = True
register_user('typed-user', 'synthetic-password', 'synthetic-password')
history_page(user, page=1)
MatchResult(True, 1, 0.1, None, 'match')
validate_app_config(Flask('type-fixture'))
_handle_password_login('login.html')
ok('ok', status=200)
transactional(operation='synthetic')
_env_int('SYNTHETIC', 1)
stats: LoginStatistics = {'total': 1, 'face': 0, 'password': 1, 'passkey': 0,
                         'last_30_days': 1, 'failed_last_7_days': 0}
result = AuthResult(True, user)
if result.user is not None:
    name: str = result.user.username
"""

INVALID = [
    ("register_user(123, 'synthetic', 'synthetic')", "arg-type"),
    ("User().username = 123", "assignment"),
    ("LoginLog().success = 'yes'", "assignment"),
    ("history_page(User(), page='1')", "arg-type"),
    ("MatchResult(True, 'wrong', None, None, 'match')", "arg-type"),
    ("validate_app_config('not-an-app')", "arg-type"),
    ("_handle_password_login(42)", "arg-type"),
    ("ok(status='200')", "arg-type"),
    ("transactional(operation=123)", "arg-type"),
    ("_env_int('SYNTHETIC', '1')", "arg-type"),
    ("AuthResult(False).user.username", "union-attr"),
    (
        "stats: LoginStatistics = {'total': '1', 'face': 0, 'password': 0, 'passkey': 0, 'last_30_days': 0, 'failed_last_7_days': 0}",
        "typeddict-item",
    ),
    (
        "payload: PublicUserPayload = {'id': 1, 'username': 'x', 'created_at': None, 'is_active': True, 'face_registered': False, 'face_samples': 0, 'passkey_count': 0, 'password_hash': 'forbidden'}",
        "typeddict-unknown-key",
    ),
]


def check(tmp_path, source):
    # Fixtures are parsed only: no real auth, queries, or route execution.
    fixture = tmp_path / "contract_fixture.py"
    fixture.write_text(source, encoding="utf-8")
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text())
    targets = [str(ROOT / path) for path in settings["tool"]["mypy"]["files"]]
    return mypy_api.run(
        [
            "--config-file",
            str(ROOT / "pyproject.toml"),
            "--no-incremental",
            "--cache-dir",
            str(tmp_path / "cache"),
            *targets,
            str(fixture),
        ]
    )


def test_valid_contracts_typecheck(tmp_path):
    output, error, status = check(tmp_path, IMPORTS + VALID)
    assert status == 0, output + error


def test_wrong_calls_and_nullable_access_are_rejected(tmp_path):
    output, error, status = check(
        tmp_path, IMPORTS + "\n".join(source for source, _ in INVALID)
    )
    assert status == 1, output + error
    offset = len(IMPORTS.splitlines()) + 1
    for index, (_, code) in enumerate(INVALID):
        expected = f"contract_fixture.py:{offset + index}: error:"
        assert any(
            expected in line and f"[{code}]" in line for line in output.splitlines()
        ), (output + error)
