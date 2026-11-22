from typing import Literal

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FLOWFORM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    core_database_url: SecretStr
    response_database_url: SecretStr
    auth0_issuer: HttpUrl
    auth0_audience: str = Field(min_length=1)
    permission_signing_secret: SecretStr
    app_mode: Literal["api", "health"] = "api"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = []

    @field_validator("auth0_issuer")
    @classmethod
    def validate_issuer(cls, value: HttpUrl) -> HttpUrl:
        if (
            value.scheme != "https"
            or value.username
            or value.password
            or value.port != 443
            or value.path != "/"
            or value.query
            or value.fragment
        ):
            raise ValueError("Auth0 issuer must be an HTTPS origin URL.")
        return value

    @field_validator("permission_signing_secret")
    @classmethod
    def validate_signing_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError(
                "Permission signing secret must contain at least 32 bytes."
            )
        return value

    @field_validator("core_database_url", "response_database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except (
            ArgumentError,
            ValueError,
        ):
            raise ValueError("Expected a SQLAlchemy database URL.") from None
        if url.drivername not in {"sqlite+aiosqlite", "postgresql+asyncpg"}:
            raise ValueError("Use the sqlite+aiosqlite or postgresql+asyncpg driver.")
        return value
