"""Application settings, read from FLOWFORM_* and DATABASE_* environment variables.

A variable name splits on its first two underscores into prefix, group and
field, so the field keeps its own underscores:
``FLOWFORM_AUTH0_MGMT_ID`` is ``flowform.auth0.mgmt_id`` and
``DATABASE_CORE_APP_USER`` is ``database.core.app_user``. Group names are
therefore single words. A field never nests deeper than its group.

Secrets may also arrive as Docker secrets: each file in ``/run/secrets`` is read
as the variable it is named after (``/run/secrets/FLOWFORM_AUTH0_MGMT_SECRET``).
An environment variable takes precedence over a ``.env`` entry, which takes
precedence over a secret file.
"""

from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from pydantic import AnyUrl, BaseModel, Field, HttpUrl, Secret, SecretStr, UrlConstraints, model_validator
from pydantic_settings import BaseSettings, EnvSettingsSource, PydanticBaseSettingsSource, SettingsConfigDict
from sqlalchemy.engine import make_url

# Async drivers only. Secret keeps credentials out of reprs and logs.
type DatabaseUrl = Secret[
    Annotated[
        AnyUrl,
        UrlConstraints(allowed_schemes=["sqlite+aiosqlite", "postgresql+asyncpg"]),
    ]
]

SECRETS_DIRECTORY = Path("/run/secrets")
DEPLOYED = ("staging", "prod")
type Name = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]


class SecretFiles(EnvSettingsSource):
    """Docker secrets: each file in the secrets directory is the variable it is named after."""

    def _load_env_vars(self) -> dict[str, str | None]:
        files = SECRETS_DIRECTORY.iterdir() if SECRETS_DIRECTORY.is_dir() else ()
        return {path.name.lower(): path.read_text(encoding="utf-8").strip() for path in files if path.is_file()}


class Database(BaseModel):
    """DATABASE_CORE_* or DATABASE_RESPONSE_*: a full URL, or the parts of a PostgreSQL one."""

    url: DatabaseUrl
    host: str | None = None
    port: int = 5432
    name: str | None = None
    app_user: str | None = None
    app_password: SecretStr | None = None
    ssl_mode: Literal["disable", "verify-full"] | None = None
    ssl_ca_file: Path | None = None

    @model_validator(mode="before")
    @classmethod
    def url_from_parts(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("url") is not None:
            return data
        required = ("host", "name", "app_user", "app_password")
        parts = {key: data.get(key) for key in required}
        if missing := [key for key, value in parts.items() if not value]:
            raise ValueError(f"Set url, or all of host, name, app_user and app_password (missing: {', '.join(missing)})")
        password = parts.get("app_password", "")
        password = password.get_secret_value() if isinstance(password, SecretStr) else str(password)
        user = quote(str(parts["app_user"]), safe="")
        port = data.get("port") or 5432
        credentials = f"{user}:{quote(password, safe='')}"
        return {**data, "url": f"postgresql+asyncpg://{credentials}@{parts['host']}:{port}/{parts['name']}"}

    @model_validator(mode="after")
    def validate_connection(self) -> Database:
        url = make_url(str(self.url.get_secret_value()))
        driver, mode, ca = url.drivername, self.ssl_mode, self.ssl_ca_file
        if driver == "sqlite+aiosqlite" and (mode is not None or ca is not None):
            raise ValueError("SSL settings apply only to PostgreSQL")
        if ca is not None and mode == "disable":
            raise ValueError("A CA file cannot be combined with disabled SSL")
        return self


class Databases(BaseModel):
    core: Database
    response: Database


class Auth0(BaseModel):
    """FLOWFORM_AUTH0_*."""

    # The tenant's host (e.g. "tenant.au.auth0.com", or a custom domain); the issuer is https://{domain}/.
    domain: str = Field(pattern=r"^[A-Za-z0-9.-]+$")
    audience: str = Field(min_length=1)
    # The namespaced access-token claim holding the FlowForm user UUID, set by
    # the Auth0 Post-Login Action (docs/architecture/authentication.md).
    user_id_claim: str = Field(default="https://flow-form.com.au/user_id", min_length=1)
    # The machine-to-machine application the Post-Login Action uses to call user
    # provisioning. Unset: no machine token is accepted.
    provisioning_client_id: str | None = None
    # The machine-to-machine application FlowForm calls the Management API with,
    # for account operations (app/integrations/auth0/management.py). Both or
    # neither; unset, account operations answer 503.
    mgmt_id: str | None = None
    mgmt_secret: SecretStr | None = None
    # The tenant's canonical domain the Management API is called on. Unset: the
    # login domain. Set it when that is a custom domain, which does not serve the
    # Management API.
    mgmt_domain: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def mgmt_credentials_paired(self) -> Auth0:
        if (self.mgmt_id is None) != (self.mgmt_secret is None):
            raise ValueError("Set both FLOWFORM_AUTH0_MGMT_ID and FLOWFORM_AUTH0_MGMT_SECRET, or neither")
        return self


class Server(BaseModel):
    # The web app's origin, e.g. "https://app.flow-form.com.au". Emailed links
    # (such as project invitations) point at pages under it.
    site_url: HttpUrl


class Cors(BaseModel):
    origins: list[str] = []


class Logging(BaseModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = True


class Tracing(BaseModel):
    # Exporters, sampling and service naming use the standard OTEL_* variables,
    # read by the OpenTelemetry SDK itself.
    enabled: bool = False


class Aws(BaseModel):
    # Credentials come from the SDK's provider chain, not from here.
    region: str = "ap-southeast-2"


class Email(BaseModel):
    # e.g. "FlowForm <notifications@flow-form.com.au>". Unset: sending is
    # disabled and no SES client is created.
    from_address: str | None = Field(default=None, min_length=3)


class OpenAI(BaseModel):
    api_key: SecretStr | None = None
    model: str = Field(default="gpt-4.1-mini", min_length=1)


class Permission(BaseModel):
    signing_secret: SecretStr = Field(min_length=32)


class Encryption(BaseModel):
    """KMS keys for survey private keys and response linkage. Both or neither."""

    kms_key_arn: str | None = Field(default=None, min_length=1)
    linkage_kms_key_arn: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def keys_paired(self) -> Encryption:
        if (self.kms_key_arn is None) != (self.linkage_kms_key_arn is None):
            raise ValueError("Set both FLOWFORM_ENCRYPTION_KMS_KEY_ARN and FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN, or neither")
        return self


class Submission(BaseModel):
    """Submission authority, separate from Auth0 and permission tokens. An unset
    private key disables issuance; verification keys alone allow saving only."""

    signing_private_key: SecretStr | None = None
    signing_key_id: Name = "primary"
    verification_keys: dict[str, str] = {}
    issuer: str = "flowform:submissions"
    audience: str = "flowform:submission-snapshots"
    lifetime_seconds: int = Field(default=604_800, ge=60, le=604_800)
    environment: Name = "development"
    store_namespace: Name = "response"


class KeyCache(BaseModel):
    """Host-wide key cache shared by all workers (app/integrations/key_cache.py).
    Workers share it only when name, capacity and directory match; use a distinct
    name per deployment on a shared host. A directory override must be a private
    (0700) tmpfs directory; the default is /dev/shm."""

    name: str = Field(default="flowform-api", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    capacity: int = Field(default=10_000, ge=1, le=1_000_000)
    directory: Path | None = None


class FlowForm(BaseModel):
    env: Literal["dev", "test", "staging", "prod"] = "dev"
    auth0: Auth0
    server: Server
    permission: Permission
    cors: Cors = Cors()
    logging: Logging = Logging()
    tracing: Tracing = Tracing()
    aws: Aws = Aws()
    email: Email = Email()
    openai: OpenAI = OpenAI()
    encryption: Encryption = Encryption()
    submission: Submission = Submission()
    cache: KeyCache = KeyCache()

    @model_validator(mode="after")
    def deployed_fails_closed(self) -> FlowForm:
        if self.env not in DEPLOYED:
            return self
        if self.server.site_url.scheme != "https":
            raise ValueError("FLOWFORM_SERVER_SITE_URL must be an HTTPS URL in staging and prod")
        if not self.cors.origins or "*" in self.cors.origins:
            raise ValueError("FLOWFORM_CORS_ORIGINS must list explicit origins in staging and prod")
        return self


class EnvironmentSettings(BaseSettings):
    """Reads the environment, then .env, then Docker secret files."""

    model_config = SettingsConfigDict(
        env_nested_delimiter="_",
        env_nested_max_split=2,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, env_settings, dotenv_settings, SecretFiles(settings_cls)


class Settings(EnvironmentSettings):
    flowform: FlowForm
    database: Databases


class DatabaseCommandSettings(EnvironmentSettings):
    """Database tools need only the selected database configuration."""

    database: dict[Literal["core", "response"], Database] = Field(min_length=1)
