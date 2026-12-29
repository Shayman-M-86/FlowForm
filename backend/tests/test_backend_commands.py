"""Shell entry points preserve arguments, exit status and cleanup."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def recorded_uv(tmp_path, monkeypatch):
    """Exercise shell entry points without executing tests or provisioning services."""
    log = tmp_path / "uv-calls.jsonl"
    uv = tmp_path / "uv"
    uv.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "with pathlib.Path(os.environ['TEST_UV_LOG']).open('a') as log:\n"
        "    log.write(json.dumps({'cwd': os.getcwd(), 'args': sys.argv[1:]}) + '\\n')\n"
        "raise SystemExit(7 if os.environ.get('TEST_UV_FAIL') in sys.argv[1:] else 0)\n"
    )
    uv.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TEST_UV_LOG", str(log))
    return log


def run_wrapper(name, cwd, *args):
    return subprocess.run(  # noqa: S603 -- fixed repository wrappers and test-owned arguments
        ["/bin/bash", str(ROOT / "scripts" / name), *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def test_test_wrapper_preserves_selection_and_exit_status_and_refuses_container_mutations(recorded_uv, tmp_path, monkeypatch):
    assert run_wrapper("run-tests.sh", tmp_path, "--clean-rebuild").returncode == 2
    assert not recorded_uv.exists()
    monkeypatch.setenv("TEST_UV_FAIL", "pytest")
    result = run_wrapper("run-tests.sh", tmp_path, "--ai", "-k", "projects", "tests/test_projects.py")
    assert result.returncode == 7
    call = json.loads(recorded_uv.read_text())
    assert call["cwd"] == str(ROOT)
    assert call["args"] == [
        "run",
        "--locked",
        "--group",
        "dev",
        "pytest",
        "-q",
        "--tb=short",
        "--show-capture=no",
        "-k",
        "projects",
        "tests/test_projects.py",
    ]


def test_check_wrapper_validates_gate_names_then_runs_remaining_gates_after_failure(recorded_uv, tmp_path, monkeypatch):
    assert run_wrapper("run-checks.sh", tmp_path, "lint", "unknown").returncode == 2
    assert not recorded_uv.exists()
    monkeypatch.setenv("TEST_UV_FAIL", "pyrefly")
    result = run_wrapper("run-checks.sh", tmp_path, "types", "lint")
    assert result.returncode == 1
    calls = [json.loads(line) for line in recorded_uv.read_text().splitlines()]
    assert [call["args"][2] for call in calls] == ["pyrefly", "ruff"]
    assert "types: exit 7" in result.stdout
    assert "lint: exit 0" in result.stdout


def test_security_wrapper_cleans_up_and_runs_all_scanners(recorded_uv, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_UV_FAIL", "pip-audit")
    assert run_wrapper("run_backend_security.sh", tmp_path).returncode == 1
    calls = [json.loads(line)["args"] for line in recorded_uv.read_text().splitlines()]
    assert len(calls) == 4
    assert "--all-groups" in calls[0] and "--no-emit-workspace" in calls[0]
    requirements = Path(calls[0][calls[0].index("--output-file") + 1])
    assert not requirements.exists()
    assert "pip-audit" in calls[1]
    assert all("bandit" in args for args in calls[2:])
