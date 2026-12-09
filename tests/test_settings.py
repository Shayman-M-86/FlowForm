"""Settings come from the FLOWFORM_* and DATABASE_* variable names the
deployment already uses, and from Docker secret files named the same way."""

import pytest
from pydantic import ValidationError

from app.core.settings import Settings

REQUIRED = {
    "FLOWFORM_AUTH0_DOMAIN": "tenant.auth0.com",
    "FLOWFORM_AUTH0_AUDIENCE": "https://api.flowform.test",
    "FLOWFORM_PERMISSION_SIGNING_SECRET": "test-only-permission-signing-key-32-bytes",
    "FLOWFORM_SERVER_SITE_URL": "https://app.flowform.test",
    "DATABASE_CORE_HOST": "core-db",
    "DATABASE_CORE_NAME": "core",
    "DATABASE_CORE_APP_USER": "app",
    "DATABASE_CORE_APP_PASSWORD": "p@ss/word",
    "DATABASE_RESPONSE_URL": "postgresql+asyncpg://app:pw@response-db:5432/response",
}


@pytest.fixture
def secrets(tmp_path, monkeypatch):
    """An empty secrets directory in place of /run/secrets."""
    monkeypatch.setattr("app.core.settings.SECRETS_DIRECTORY", tmp_path)
    return tmp_path


def load(monkeypatch, **variables: str | None) -> Settings:
    """Settings from REQUIRED plus ``variables``; None leaves a variable unset."""
    for name, value in {**REQUIRED, **variables}.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    return Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_variable_names_split_into_group_and_field(monkeypatch, secrets):
    settings = load(monkeypatch, FLOWFORM_AUTH0_MGMT_ID="client", FLOWFORM_AUTH0_MGMT_SECRET="secret", FLOWFORM_LOGGING_LEVEL="DEBUG")
    assert settings.flowform.auth0.domain == "tenant.auth0.com"
    assert settings.flowform.auth0.mgmt_id == "client"
    assert str(settings.flowform.server.site_url) == "https://app.flowform.test/"
    assert settings.flowform.logging.level == "DEBUG"
    assert str(settings.database.response.url.get_secret_value()) == REQUIRED["DATABASE_RESPONSE_URL"]


def test_a_postgres_url_is_built_from_its_parts(monkeypatch, secrets):
    settings = load(monkeypatch, DATABASE_CORE_PORT="6432")
    assert str(settings.database.core.url.get_secret_value()) == "postgresql+asyncpg://app:p%40ss%2Fword@core-db:6432/core"


def test_missing_parts_are_named(monkeypatch, secrets):
    with pytest.raises(ValidationError, match="missing: host"):
        load(monkeypatch, DATABASE_CORE_HOST=None)


def test_iam_authentication_is_refused(monkeypatch, secrets):
    with pytest.raises(ValidationError, match=r"database\.core\.auth_mode"):
        load(monkeypatch, DATABASE_CORE_AUTH_MODE="iam")


def test_secrets_are_read_from_files_named_after_their_variable(monkeypatch, secrets):
    (secrets / "FLOWFORM_AUTH0_MGMT_SECRET").write_text("from-file\n")
    (secrets / "DATABASE_CORE_APP_PASSWORD").write_text("file-pw")
    settings = load(monkeypatch, DATABASE_CORE_APP_PASSWORD=None, FLOWFORM_AUTH0_MGMT_ID="client")
    secret = settings.flowform.auth0.mgmt_secret
    assert secret is not None and secret.get_secret_value() == "from-file"
    assert str(settings.database.core.url.get_secret_value()) == "postgresql+asyncpg://app:file-pw@core-db:5432/core"


def test_an_environment_variable_wins_over_a_secret_file(monkeypatch, secrets):
    (secrets / "FLOWFORM_AUTH0_MGMT_SECRET").write_text("from-file")
    settings = load(monkeypatch, FLOWFORM_AUTH0_MGMT_ID="client", FLOWFORM_AUTH0_MGMT_SECRET="from-env")
    secret = settings.flowform.auth0.mgmt_secret
    assert secret is not None and secret.get_secret_value() == "from-env"


def test_variables_the_api_does_not_use_are_ignored(monkeypatch, secrets):
    load(monkeypatch, FLOWFORM_AUTH0_CLIENT_ID="spa", FLOWFORM_LOGGING_LOG_JSON="true", FLOWFORM_TRACING_SAMPLE_RATIO="0.5")


@pytest.mark.parametrize(
    "variables",
    [
        {"FLOWFORM_SERVER_SITE_URL": "http://app.flowform.test", "FLOWFORM_CORS_ORIGINS": '["https://app.flowform.test"]'},
        {"FLOWFORM_CORS_ORIGINS": "[]"},
        {"FLOWFORM_CORS_ORIGINS": '["*"]'},
    ],
    ids=["http site", "no origins", "any origin"],
)
def test_staging_and_prod_fail_closed(monkeypatch, secrets, variables):
    with pytest.raises(ValidationError):
        load(monkeypatch, FLOWFORM_ENV="prod", **variables)


def test_prod_with_https_and_explicit_origins_loads(monkeypatch, secrets):
    settings = load(monkeypatch, FLOWFORM_ENV="prod", FLOWFORM_CORS_ORIGINS='["https://app.flowform.test"]')
    assert settings.flowform.env == "prod"
