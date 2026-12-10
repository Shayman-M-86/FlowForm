"""Contracts used by FlowForm's frontend generation and deployment automation."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
import yaml
from litestar import Litestar, get
from litestar.routes import HTTPRoute
from litestar.serialization import encode_json
from litestar.testing import TestClient

from app.core.app import create_app
from app.core.factory_functions import cors_config
from scripts.export_openapi import build_schema
from scripts.export_schema import render_schema
from tests.settings_values import make_settings

ROOT = Path(__file__).resolve().parents[1]


def test_schema_export_is_offline_and_keeps_database_boundaries(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Schema export tried to read deployment settings or open a connection")

    monkeypatch.setattr("app.core.settings.Settings.__init__", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    core = render_schema("core")
    response = render_schema("response")
    assert "CREATE TABLE users" in core
    assert "CREATE TABLE encrypted_responses" not in core
    assert "CREATE TABLE encrypted_responses" in response
    assert "CREATE TABLE users" not in response
    assert core.index("CREATE TABLE survey_versions") < core.index("ALTER TABLE surveys ADD CONSTRAINT fk_surveys_published_version_same_survey")
    assert "SET search_path" not in core


@pytest.mark.parametrize("database", ["core", "response"])
def test_schema_snapshot_is_current_and_drift_check_never_writes(database, tmp_path):
    snapshot = ROOT / "schema" / f"{database}.sql"
    assert snapshot.read_text() == render_schema(database)
    output = tmp_path / f"{database}.sql"
    command = [sys.executable, "-m", "scripts.export_schema", database, "--output", str(output)]
    generated = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)  # noqa: S603 -- fixed module and test paths
    assert generated.returncode == 0
    assert output.read_bytes() == snapshot.read_bytes()
    output.write_text("stale schema\n")
    checked = subprocess.run([*command, "--check"], cwd=ROOT, capture_output=True, check=False)  # noqa: S603 -- fixed module and test paths
    assert checked.returncode == 1
    assert output.read_text() == "stale schema\n"


@pytest.fixture
def recorded_uv(tmp_path, monkeypatch):
    """Exercise shell entry points without executing tests or provisioning services."""
    log = tmp_path / "uv-calls.jsonl"
    uv = tmp_path / "uv"
    uv.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "with pathlib.Path(os.environ['MIGRATION_UV_LOG']).open('a') as log:\n"
        "    log.write(json.dumps({'cwd': os.getcwd(), 'args': sys.argv[1:]}) + '\\n')\n"
        "raise SystemExit(7 if os.environ.get('MIGRATION_UV_FAIL') in sys.argv[1:] else 0)\n"
    )
    uv.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("MIGRATION_UV_LOG", str(log))
    return log


def run_wrapper(name, cwd, *args):
    return subprocess.run(  # noqa: S603 -- fixed repository wrappers and test-owned arguments
        ["/bin/bash", str(ROOT / "scripts" / name), *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def test_test_wrapper_preserves_selection_and_exit_status(recorded_uv, tmp_path, monkeypatch):
    monkeypatch.setenv("MIGRATION_UV_FAIL", "pytest")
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


def test_test_wrapper_refuses_legacy_container_mutations(recorded_uv, tmp_path):
    result = run_wrapper("run-tests.sh", tmp_path, "--clean-rebuild")
    assert result.returncode == 2
    assert "manage services separately" in result.stderr
    assert not recorded_uv.exists()


def test_check_wrapper_runs_remaining_gates_after_failure(recorded_uv, tmp_path, monkeypatch):
    monkeypatch.setenv("MIGRATION_UV_FAIL", "pyrefly")
    result = run_wrapper("run-checks.sh", tmp_path, "types", "lint")
    assert result.returncode == 1
    calls = [json.loads(line) for line in recorded_uv.read_text().splitlines()]
    assert [call["args"][2] for call in calls] == ["pyrefly", "ruff"]
    assert "types: exit 7" in result.stdout
    assert "lint: exit 0" in result.stdout


def test_check_wrapper_validates_all_gate_names_before_running(recorded_uv, tmp_path):
    assert run_wrapper("run-checks.sh", tmp_path, "lint", "unknown").returncode == 2
    assert not recorded_uv.exists()


def test_security_wrapper_cleans_up_and_runs_all_scanners(recorded_uv, tmp_path, monkeypatch):
    monkeypatch.setenv("MIGRATION_UV_FAIL", "pip-audit")
    assert run_wrapper("run_backend_security.sh", tmp_path).returncode == 1
    calls = [json.loads(line)["args"] for line in recorded_uv.read_text().splitlines()]
    assert len(calls) == 4
    assert "--all-groups" in calls[0] and "--no-emit-workspace" in calls[0]
    requirements = Path(calls[0][calls[0].index("--output-file") + 1])
    assert not requirements.exists()
    assert "pip-audit" in calls[1]
    assert all("bandit" in args for args in calls[2:])


def test_offline_schema_matches_the_complete_runtime_schema():
    runtime = create_app(make_settings())
    assert build_schema() == json.loads(encode_json(runtime.openapi_schema.to_schema()))


def test_schema_export_needs_no_settings_clients_or_connections(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline export tried to construct runtime infrastructure")

    monkeypatch.setattr("app.core.settings.Settings.__init__", forbidden)
    monkeypatch.setattr("httpx.AsyncClient.__init__", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setenv("FLOWFORM_TRACING_ENABLED", "true")
    schema = build_schema()
    assert "/health/ready" in schema["paths"]
    assert schema["security"] == []
    assert "/users/provision" not in schema["paths"]
    assert "parameters" not in schema["paths"]["/health/ready"]["get"]


def test_frontend_permission_metadata_matches_every_route():
    runtime = create_app(make_settings())
    paths = runtime.openapi_schema.to_schema()["paths"]
    checked = 0
    for route in runtime.routes:
        if not isinstance(route, HTTPRoute) or route.path_format not in paths:
            continue
        for method, (handler, _) in route.route_handler_map.items():
            operation = paths[route.path_format].get(method.lower())
            if operation is None:
                continue
            permission = handler.opt.get("permission")
            assert operation.get("x-flowform-rbac") == ({"permission": permission} if permission else None)
            checked += 1
    assert checked == sum(len(set(item) & {"get", "post", "put", "patch", "delete"}) for item in paths.values())


def export(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 -- fixed module and test-owned paths
        [sys.executable, "-m", "scripts.export_openapi", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_export_is_deterministic_and_check_does_not_overwrite(tmp_path):
    output = tmp_path / "nested" / "openapi.yaml"
    assert export("--output", str(output), "--check").returncode == 1
    assert not output.exists()
    assert export("--output", str(output)).returncode == 0
    original = output.read_bytes()
    assert yaml.safe_load(original) == build_schema()
    assert export("--output", str(output)).returncode == 0
    assert output.read_bytes() == original
    assert export("--output", str(output), "--check").returncode == 0
    output.write_text("stale contract\n")
    result = export("--output", str(output), "--check")
    assert result.returncode == 1
    assert "is out of date" in result.stderr
    assert output.read_text() == "stale contract\n"


def test_export_wrapper_accepts_pnpm_separator_from_another_directory(tmp_path):
    output = tmp_path / "openapi.yaml"
    result = subprocess.run(  # noqa: S603 -- fixed wrapper and test-owned output
        ["/bin/bash", str(ROOT / "scripts/export-openapi.sh"), "--", "--output", str(output)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert yaml.safe_load(output.read_text()) == build_schema()


@contextmanager
def health_server(status):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/health/ready"
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(("status", "exit_code"), [(200, 0), (503, 1), (401, 1)])
def test_container_probe_reports_readiness(status, exit_code):
    with health_server(status) as url:
        result = subprocess.run(  # noqa: S603 -- fixed probe and loopback test server
            [sys.executable, str(ROOT / "scripts/healthcheck.py"), "--url", url],
            capture_output=True,
            check=False,
        )
    assert result.returncode == exit_code


def test_browser_tracing_and_permission_headers_pass_cors_preflight():
    @get("/probe")
    async def probe() -> None:
        return None

    cors = cors_config(make_settings(cors={"origins": ["https://studio.flowform.test"]}))
    with TestClient(Litestar([probe], cors_config=cors)) as client:
        response = client.options(
            "/probe",
            headers={
                "Origin": "https://studio.flowform.test",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization,flowform-permission-token,traceparent,tracestate,baggage",
            },
        )
        actual = client.get("/probe", headers={"Origin": "https://studio.flowform.test"})
    assert response.status_code == 204
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "FlowForm-Permission-Token" in actual.headers["access-control-expose-headers"]
    assert "X-Request-ID" in actual.headers["access-control-expose-headers"]
