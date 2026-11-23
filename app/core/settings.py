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
    permission_signing_secret: SecretStr = Field(min_length=32)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = []
    # The standard OpenTelemetry switch, unprefixed. Other OTEL_* variables are
    # read by the OpenTelemetry SDK itself.
    otel_sdk_disabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("OTEL_SDK_DISABLED", "otel_sdk_disabled"),
    )
