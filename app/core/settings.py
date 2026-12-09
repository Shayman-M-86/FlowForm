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
    model_validator,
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
    # The Auth0 machine-to-machine application FlowForm calls the Management API
    # with, for account operations (app/integrations/auth0/management.py). Both
    # or neither; unset, account operations answer 503.
    auth0_management_client_id: str | None = None
    auth0_management_client_secret: SecretStr | None = None
    # The tenant's canonical domain (e.g. "tenant.au.auth0.com") the Management
    # API is called on. Unset: the issuer's host. Set it when the issuer is a
    # custom domain, so the token audience is the tenant's Management API.
    auth0_management_domain: str | None = Field(default=None, min_length=1)
    permission_signing_secret: SecretStr = Field(min_length=32)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = []
    openai_api_key: SecretStr | None = None
    openai_model: str = Field(default="gpt-4.1-mini", min_length=1)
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
    # Submission authority is separate from Auth0 and permission tokens. Unset
    # private key disables issuance; public keys alone enable a save-only role.
    submission_signing_private_key: SecretStr | None = None
    submission_signing_key_id: str = Field(default="primary", min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    submission_verification_keys: dict[str, str] = {}
    submission_issuer: str = "flowform:submissions"
    submission_audience: str = "flowform:submission-snapshots"
    submission_lifetime_seconds: int = Field(default=604_800, ge=60, le=604_800)
    submission_environment: str = Field(default="development", min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    submission_store_namespace: str = Field(default="response", min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    submission_encryption_kms_key: str | None = Field(default=None, min_length=1)
    submission_linkage_kms_key: str | None = Field(default=None, min_length=1)
    # The standard OpenTelemetry switch, unprefixed. Other OTEL_* variables are
    # read by the OpenTelemetry SDK itself.
    otel_sdk_disabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("OTEL_SDK_DISABLED", "otel_sdk_disabled"),
    )

    @model_validator(mode="after")
    def management_credentials_paired(self) -> Settings:
        if (self.auth0_management_client_id is None) != (self.auth0_management_client_secret is None):
            raise ValueError("Set both FLOWFORM_AUTH0_MANAGEMENT_CLIENT_ID and FLOWFORM_AUTH0_MANAGEMENT_CLIENT_SECRET, or neither")
        return self

    @model_validator(mode="after")
    def submission_kms_keys_paired(self) -> Settings:
        if (self.submission_encryption_kms_key is None) != (self.submission_linkage_kms_key is None):
            raise ValueError("Set both submission KMS keys or neither")
        return self
