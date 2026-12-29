"""Migration from legacy deployment settings to the current API configuration."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.runtime_config import translate

ROOT = Path(__file__).resolve().parents[1]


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
