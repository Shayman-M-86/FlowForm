from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AliasChoices,
    AnyUrl,
    Field,
    HttpUrl,
    Secret,
    SecretStr,
    UrlConstraints,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

# Async drivers only. Secret keeps credentials out of reprs and logs.
type DatabaseUrl = Secret[
    Annotated[
        AnyUrl,
        UrlConstraints(allowed_schemes=["sqlite+aiosqlite", "postgresql+asyncpg"]),
    ]
]
type HttpsUrl = Annotated[HttpUrl, UrlConstraints(allowed_schemes=["https"])]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FLOWFORM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    core_database_url: DatabaseUrl
    response_database_url: DatabaseUrl
    auth0_issuer: HttpsUrl
    auth0_audience: str = Field(min_length=1)
    # The namespaced access-token claim holding the FlowForm user UUID, set by
    # the Auth0 Post-Login Action (docs/architecture/authentication.md).
    auth0_user_id_claim: str = Field(default="https://flow-form.com.au/user_id", min_length=1)
    # The Auth0 machine-to-machine application the Post-Login Action uses to
    # call user provisioning. Unset: no machine token is accepted.
    auth0_provisioning_client_id: str | None = None
    permission_signing_secret: SecretStr = Field(min_length=32)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = []
    # Host-wide key cache shared by all workers (see app/integrations/key_cache.py).
    # Workers share it only when name, capacity and directory match; use a
    # distinct name per deployment on a shared host. A directory override must
    # be a private (0700) tmpfs directory; the default is /dev/shm.
    key_cache_name: str = Field(default="flowform-api", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    key_cache_capacity: int = Field(default=10_000, ge=1, le=1_000_000)
    key_cache_directory: Path | None = None
    # Email (app/capabilities/email), e.g. "FlowForm <notifications@flow-form.com.au>".
    # Unset: sending is disabled and no SES client is created. AWS credentials
    # come from the SDK's provider chain, not from here.
    # The web app's origin, e.g. "https://app.flow-form.com.au". Emailed links
    # (such as project invitations) point at pages under it.
    site_url: HttpUrl
    email_from_address: str | None = Field(default=None, min_length=3)
    aws_region: str = "ap-southeast-2"
    # The standard OpenTelemetry switch, unprefixed. Other OTEL_* variables are
    # read by the OpenTelemetry SDK itself.
    otel_sdk_disabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("OTEL_SDK_DISABLED", "otel_sdk_disabled"),
    )
