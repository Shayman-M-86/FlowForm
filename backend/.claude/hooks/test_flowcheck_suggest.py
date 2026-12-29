"""Tests for the FlowCheck suggestion hook: `uv run pytest .claude/hooks`."""

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

HOOK = Path(__file__).with_name("flowcheck_suggest.py")
ROOT = Path(__file__).resolve().parents[2]


def run(tool: str, tool_input: dict, session: str | None = None, cwd: Path = ROOT) -> str:
    event = {"session_id": session or uuid.uuid4().hex, "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}
    result = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True, check=False)
    assert result.returncode == 0
    if not result.stdout:
        return ""
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in output  # suggestions only, never a decision
    return output["additionalContext"]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('grep -rn "def get_grant" app/', "query locate get_grant"),
        ("rg 'async def\\s+create_app' app", "query locate create_app"),
        ('grep -rn "class PermissionGuard" .', "query locate PermissionGuard"),
        ('rg "response_for\\(" app', "query callers response_for"),
        ('grep -n "def \\|class " app/api/errors.py', "query outline app/api/errors.py"),
        ('rg -n "from app.api.errors import"', "query consumers app/api/errors.py"),
        ("rg log_failure", "query locate log_failure"),
        ("cd app && grep -rn 'def log_failure' . | head", "query locate log_failure"),
        ("git grep -n 'def log_failure'", "query locate log_failure"),
        ("uv run --group flowcheck flowcheck diff", "`flowcheck` is on PATH"),
        ("uv run radon cc app", "flowcheck hotspots"),
        (".venv/bin/flowcheck check", "`flowcheck` is on PATH"),
        ("uv run python -m flowcheck rules", "`flowcheck` is on PATH"),
    ],
)
def test_suggests(command: str, expected: str) -> None:
    assert expected in run("Bash", {"command": command})


@pytest.mark.parametrize(
    "command",
    [
        "ls app",
        'grep -rn "def get_grant" tests/',
        'rg "TODO" app',
        'rg "user" app',  # ordinary word, likely text
        'rg -t md "PermissionGuard"',
        'grep -rn "log_failure" docs/',
        "rg 'some error message' app",
        "uv run pytest",
        "flowcheck diff",
        "uv run pytest packages/flowcheck/tests -q",
        "uv run ruff check packages/flowcheck",
        "cat packages/flowcheck/README.md",
    ],
)
def test_stays_quiet(command: str) -> None:
    assert run("Bash", {"command": command}) == ""


def test_grep_tool() -> None:
    assert "query locate get_grant" in run("Grep", {"pattern": "def get_grant", "path": str(ROOT / "app")})
    assert run("Grep", {"pattern": "def get_grant", "path": str(ROOT / "tests")}) == ""
    assert run("Grep", {"pattern": "get_grant", "glob": "*.md"}) == ""


def test_paths_are_relative_to_the_shell_directory() -> None:
    venv = ROOT / ".venv/lib"
    venv.mkdir(parents=True, exist_ok=True)
    assert run("Bash", {"command": "grep -rn 'def _normalize_annotation' ."}, cwd=venv) == ""
    assert "query locate get_grant" in run("Bash", {"command": "grep -rn 'def get_grant' ."}, cwd=ROOT / "app")
    assert "query outline app/api/errors.py" in run("Bash", {"command": 'grep -n "def \\|class " errors.py'}, cwd=ROOT / "app/api")
    assert run("Bash", {"command": "rg 'def get_grant' /tmp"}) == ""


def test_once_per_session() -> None:
    session = uuid.uuid4().hex
    assert run("Bash", {"command": "rg 'def get_grant' app"}, session)
    assert run("Bash", {"command": "grep -rn 'def get_grant' app"}, session) == ""
    assert run("Bash", {"command": "rg 'def log_failure' app"}, session)


def test_bad_input_is_silent() -> None:
    result = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True, check=False)
    assert (result.returncode, result.stdout) == (0, "")
