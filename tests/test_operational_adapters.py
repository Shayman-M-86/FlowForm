"""Offline deployment contracts: no PostgreSQL or AWS service is contacted."""

import json
import logging
import os
import ssl
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import msgspec
import pytest
from jsonschema import Draft202012Validator, FormatChecker
from litestar.testing import TestClient

from app.api.problems import ProblemDetails, ValidationProblem
from app.core.app import create_app
from app.core.settings import Database, DatabaseCommandSettings
from app.database.config import database_config
from app.features.surveys.schemas import SaveContentRequest
from app.integrations.structured_logging import ContextFilter, JsonFormatter, request_context
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from scripts.export_openapi import build_schema
from scripts.runtime_config import translate
from tests.settings_values import make_settings

ROOT = Path(__file__).resolve().parents[1]


def test_postgres_connections_keep_password_auth_and_generic_verified_tls():
    database = Database(url="postgresql+asyncpg://app:password@db.invalid/core", ssl_mode="verify-full")
    config = database_config(database, "core")
    args = config.engine_config.connect_args
    assert isinstance(args, dict)
    assert args["ssl"].check_hostname
    assert args["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert "password" not in args  # no cloud token callback overrides the URL
    assert config.connection_string == "postgresql+asyncpg://app:password@db.invalid/core"


def test_database_tools_need_only_the_selected_database():
    settings = DatabaseCommandSettings(_env_file=None, database={"core": {"url": "postgresql+asyncpg://app@db/core"}})
    assert list(settings.database) == ["core"]
    database = Database.model_validate({"host": "db", "name": "core", "app_user": "app", "app_password": "password"})
    assert str(database.url.get_secret_value()) == "postgresql+asyncpg://app:password@db:5432/core"


def test_frozen_migrations_compile_offline_without_application_configuration():
    for database in ["core", "response"]:
        env = {key: value for key, value in os.environ.items() if not key.startswith(("FLOWFORM_", "DATABASE_"))}
        env[f"DATABASE_{database.upper()}_URL"] = f"postgresql+asyncpg://app@db.invalid/{database}"
        result = subprocess.run(  # noqa: S603 -- fixed offline migration command, no service is started
            ["/bin/bash", str(ROOT / "scripts/migrate.sh"), database, "upgrade", "head", "--sql"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert f"{database}_0001" in result.stdout
        assert ("CREATE TABLE users" in result.stdout) == (database == "core")
        assert ("CREATE TABLE encrypted_responses" in result.stdout) == (database == "response")


def test_structured_context_is_captured_before_queueing():
    token = request_context.set({"request_id": "request-1", "method": "GET", "path": "/projects/{project_id}"})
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
        assert client.get("/health/live", headers={"X-Request-ID": identifier}).headers["x-request-id"] == identifier
        replacement = client.get("/health/live", headers={"X-Request-ID": "untrusted-value"}).headers["x-request-id"]
        assert UUID(replacement)
        denied = client.get("/projects")
        assert denied.status_code == 401
        assert UUID(denied.headers["x-request-id"])


def test_runtime_translation_preserves_explicit_otel_and_refuses_wrong_linkage_resource():
    result = translate(
        {
            "FLOWFORM_TRACING_OTLP_ENDPOINT": "http://alloy:4317",
            "FLOWFORM_TRACING_SAMPLE_RATIO": "0.2",
            "FLOWFORM_TRACING_SERVICE_NAME": "old",
            "OTEL_SERVICE_NAME": "new",
            "FLOWFORM_APP_SECRET_KEY": "never-reuse",
        }
    )
    assert result["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://alloy:4317"
    assert result["OTEL_EXPORTER_OTLP_INSECURE"] == "true"
    assert result["OTEL_TRACES_SAMPLER"] == "parentbased_traceidratio"
    assert result["OTEL_SERVICE_NAME"] == "new"
    assert "FLOWFORM_APP_SECRET_KEY" not in result
    assert "FLOWFORM_PERMISSION_SIGNING_SECRET" not in result
    with pytest.raises(ValueError, match="not a KMS key"):
        translate({"FLOWFORM_ENCRYPTION_LINKAGE_SECRET_ARN": "legacy"})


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


def test_configuration_tools_round_trip_private_values_and_redact_errors(tmp_path):
    source = tmp_path / "old.env"
    output = tmp_path / "new.env"
    sentinel = "private-migration-test-value"
    source.write_text(
        f'FLOWFORM_AUTH0_DOMAIN=tenant.invalid\nFLOWFORM_AUTH0_AUDIENCE=api\nFLOWFORM_SERVER_SITE_URL=https://studio.invalid\nFLOWFORM_PERMISSION_SIGNING_SECRET={sentinel}\nDATABASE_CORE_URL="sqlite+aiosqlite:///:memory:"\nDATABASE_RESPONSE_URL="sqlite+aiosqlite:///:memory:"\nFLOWFORM_TRACING_OTLP_ENDPOINT=http://alloy:4317\n'
    )
    translated = subprocess.run(  # noqa: S603 -- fixed migration tools and test-owned paths
        [sys.executable, "-m", "scripts.runtime_config", "--input", str(source), "--output", str(output)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert translated.returncode == 0
    assert sentinel not in translated.stdout
    assert output.stat().st_mode & 0o777 == 0o600
    env = {key: value for key, value in os.environ.items() if not key.startswith(("FLOWFORM_", "DATABASE_"))}
    command = [sys.executable, "-m", "scripts.validate_config", "api", "--env-file", str(output), "--secrets-dir", str(tmp_path / "absent")]
    invalid = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=False)  # noqa: S603 -- fixed validation command
    assert invalid.returncode == 1  # signing secret too short
    assert sentinel not in invalid.stdout + invalid.stderr
    output.write_text(output.read_text().replace(sentinel, sentinel * 2))
    valid = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=False)  # noqa: S603 -- fixed validation command
    assert valid.returncode == 0, valid.stdout + valid.stderr
    required = subprocess.run([*command, "--require-submissions"], cwd=ROOT, env=env, capture_output=True, check=False)  # noqa: S603 -- fixed validation command
    assert required.returncode == 1


def test_frontend_fixtures_follow_the_current_contracts():
    fixtures = json.loads((ROOT / "examples/frontend-contracts.json").read_text())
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
