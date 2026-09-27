"""Check that pinned formatting/lint gates reject real mistakes without edits."""

import ast
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip(
    "black", reason="Install requirements-ci.txt for quality gate tests"
)
pytest.importorskip("ruff", reason="Install requirements-ci.txt for quality gate tests")

ROOT = Path(__file__).resolve().parents[1]


def run_tool(tool, *args):
    return subprocess.run(
        [sys.executable, "-m", tool, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_black_rejects_bad_layout_without_modifying_input(tmp_path):
    path = tmp_path / "arbitrary_project_module.py"
    source = "def add(a,b):\n return a+b\n"
    path.write_text(source, encoding="utf-8")
    result = run_tool(
        "black", "--config", str(ROOT / "pyproject.toml"), "--check", str(path)
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "would reformat" in result.stderr
    assert path.read_text() == source


@pytest.mark.parametrize(
    "source, code",
    [
        ("import os\n", "F401"),
        ("value = undefined_name\n", "F821"),
        ("a = 1; b = 2\n", "E702"),
    ],
)
def test_ruff_rejects_correctness_and_import_errors(tmp_path, source, code):
    path = tmp_path / "arbitrary_project_module.py"
    path.write_text(source, encoding="utf-8")
    result = run_tool(
        "ruff", "check", "--config", str(ROOT / "pyproject.toml"), str(path)
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert code in result.stdout
    assert path.read_text() == source


def test_black_preserves_ast_and_ruff_accepts_formatted_code(tmp_path):
    path = tmp_path / "arbitrary_project_module.py"
    source = "def add(a,b):\n return a+b\n"
    path.write_text(source, encoding="utf-8")
    result = run_tool("black", "--config", str(ROOT / "pyproject.toml"), str(path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert ast.dump(ast.parse(path.read_text())) == ast.dump(ast.parse(source))
    assert (
        run_tool(
            "black", "--config", str(ROOT / "pyproject.toml"), "--check", str(path)
        ).returncode
        == 0
    )
    assert (
        run_tool(
            "ruff", "check", "--config", str(ROOT / "pyproject.toml"), str(path)
        ).returncode
        == 0
    )
