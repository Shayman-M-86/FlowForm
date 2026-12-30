"""Offline deployment contracts: no PostgreSQL or AWS service is contacted."""

import json
import logging
import ssl
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import msgspec
from jsonschema import Draft202012Validator, FormatChecker
from litestar.testing import TestClient

from app.api.problems import ProblemDetails, ValidationProblem
from app.core.app import create_app
from app.core.settings import Database, DatabaseCommandSettings
from app.database.config import connection_tls
from app.features.surveys.schemas import SaveContentRequest
from app.integrations.structured_logging import ContextFilter, JsonFormatter, request_context
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from scripts.export_openapi import build_schema
from tests.settings_values import make_settings

ROOT = Path(__file__).resolve().parents[1]


def test_deployment_probes_and_invitation_redaction_follow_api_routes():
    paths = build_schema()["paths"]
    health = "/api/v1/health/"
    ready = health + "ready"
    profile = "/api/v1/account/profile"
    resolve = "/api/v1/account/invitations/resolve/"
    assert "get" in paths[health + "live"]
    assert "get" in paths[ready]
    assert "get" in paths[profile]
    assert resolve + "{token}" in paths
    assert resolve + "{token}/accept" in paths

    infra = ROOT.parent / "infra"
    assert f'default="http://127.0.0.1:5000{ready}"' in (ROOT / "scripts/healthcheck.py").read_text()
    bootstrap = (infra / "machine-images/definitions/app/host-assets/bin/bootstrap-app.sh").read_text()
    assert 'wait_for_http "http://${APP_PRIVATE_IP}:5000' + ready + '"' in bootstrap
    verify = (infra / "deployment/proxmox/scripts/lib/cmd_verify.sh").read_text()
    assert "for probe in live ready; do" in verify
    assert '"https://${API_DOMAIN}' + health + '${probe}"' in verify
    assert '"https://${API_DOMAIN}' + profile + '"' in verify

    for config in (
        "images/caddy/Caddyfile",
        "runtime/proxmox/hybrid/services/caddy/Caddyfile",
        "runtime/proxmox/rehearsal/services/caddy/Caddyfile.proxy",
    ):
        lines = {line.strip() for line in (infra / "containers" / config).read_text().splitlines()}
        assert f"health_uri {ready}" in lines, config
        assert "request>headers>Referer replace REDACTED" in lines, config
        assert f'request>uri regexp "^({resolve})[^/?]+" "${{1}}[REDACTED]"' in lines, config


def test_postgres_connections_keep_password_auth_and_generic_verified_tls():
    database = Database(url="postgresql+asyncpg://app:password@db.invalid/core", ssl_mode="verify-full")
    tls = connection_tls(database)
    assert isinstance(tls, ssl.SSLContext)
    assert tls.check_hostname
    assert tls.verify_mode == ssl.CERT_REQUIRED


def test_database_tools_need_only_the_selected_database():
    settings = DatabaseCommandSettings(_env_file=None, database={"core": {"url": "postgresql+asyncpg://app@db/core"}})
    assert list(settings.database) == ["core"]
    database = Database.model_validate({"host": "db", "name": "core", "app_user": "app", "app_password": "password"})
    assert str(database.url.get_secret_value()) == "postgresql+asyncpg://app:password@db:5432/core"


def test_structured_context_is_captured_before_queueing():
    token = request_context.set({"request_id": "request-1", "method": "GET", "path": "/api/v1/projects/{project_id}"})
    record = logging.LogRecord("example", logging.INFO, __file__, 1, "Result %s", ("ok",), None)
    try:
        ContextFilter().filter(record)
    finally:
        request_context.reset(token)
    payload = json.loads(JsonFormatter().format(record))
    assert payload["request_id"] == "request-1"
    assert payload["level"] == "info" and payload["message"] == "Result ok"
    assert request_context.get() is None


def test_request_ids_are_preserved_or_replaced_without_leaking_tokens(mock_user_auth):
    with TestClient(create_app(make_settings())) as client:
        identifier = "00000000-0000-0000-0000-000000000123"
        assert client.get("/api/v1/health/live", headers={"X-Request-ID": identifier}).headers["x-request-id"] == identifier
        replacement = client.get("/api/v1/health/live", headers={"X-Request-ID": "untrusted-value"}).headers["x-request-id"]
        assert UUID(replacement)
        denied = client.get("/api/v1/projects")
        assert denied.status_code == 401
        assert UUID(denied.headers["x-request-id"])


def test_new_signing_material_is_private_and_never_overwrites(tmp_path):
    directory = tmp_path / "secrets"
    command = [sys.executable, "-m", "scripts.generate_signing_keys", "--directory", str(directory), "--key-id", "new-key"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603 -- fixed tool and test paths
    assert result.returncode == 0, result.stderr
    secret = (directory / "FLOWFORM_PERMISSION_SIGNING_SECRET").read_text()
    assert len(secret) >= 32 and secret not in result.stdout
    assert directory.stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in directory.iterdir())
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    assert subprocess.run(command, cwd=ROOT, capture_output=True, check=False).returncode != 0  # noqa: S603 -- fixed tool and test paths
    assert before == {path.name: path.read_bytes() for path in directory.iterdir()}


def test_frontend_fixtures_follow_the_current_contracts():
    fixtures = json.loads((Path(__file__).parent / "fixtures/frontend-contracts.json").read_text())
    SurveyContent.model_validate(fixtures["survey_document"])
    SaveContentRequest.model_validate(fixtures["save_content"])
    for name in ("snapshot", "cleared_snapshot", "unanswered_snapshot"):
        msgspec.convert(fixtures[name], SubmissionSnapshot)
    schemas = build_schema()["components"]
    Draft202012Validator({"$ref": "#/components/schemas/ProfileResponse", "components": schemas}, format_checker=FormatChecker()).validate(
        fixtures["profile"]
    )
    ValidationProblem.model_validate(fixtures["validation_problem"])
    ProblemDetails.model_validate(fixtures["permission_problem"])
