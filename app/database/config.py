import ssl
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import override

from advanced_alchemy.config import AsyncSessionConfig
from advanced_alchemy.extensions.litestar import EngineConfig, SQLAlchemyAsyncConfig
from litestar import Litestar
from sqlalchemy.engine import make_url

from app.core.settings import Database, Settings
from app.models.orm import CoreBase, ResponseBase


class DatabaseConfig(SQLAlchemyAsyncConfig):
    @asynccontextmanager
    async def resources(self) -> AsyncGenerator[None]:
        try:
            yield
        finally:
            if self.engine_instance is not None:
                await self.engine_instance.dispose()

    @override
    @asynccontextmanager
    async def lifespan(self, app: Litestar) -> AsyncGenerator[None]:
        async with self.resources(), super().lifespan(app):
            yield


SERVER_SETTINGS = {"statement_timeout": "30000", "lock_timeout": "10000"}
CORE_BIND_KEY = "core"
RESPONSE_BIND_KEY = "response"
# What a project's default response-store record points at: this deployment's
# own response database, by its binding (never credentials). Creating a project
# records it; it does not provision a database.
PLATFORM_RESPONSE_STORE = {"bind_key": RESPONSE_BIND_KEY}


def database_configs(settings: Settings) -> tuple[DatabaseConfig, DatabaseConfig]:
    return (
        database_config(settings.database.core, CORE_BIND_KEY),
        database_config(settings.database.response, RESPONSE_BIND_KEY),
    )


def database_config(database: Database, bind: str) -> DatabaseConfig:
    url = make_url(str(database.url.get_secret_value()))
    args: dict = {}
    if url.drivername == "postgresql+asyncpg":
        args["server_settings"] = SERVER_SETTINGS
        tls = connection_tls(database)
        if tls is not None:
            args["ssl"] = tls
    return DatabaseConfig(
        bind_key=bind,
        connection_string=url.render_as_string(hide_password=False),
        engine_dependency_key=f"{bind}_engine",
        session_dependency_key=f"{bind}_session",
        metadata=CoreBase.metadata if bind == CORE_BIND_KEY else ResponseBase.metadata,
        engine_config=EngineConfig(hide_parameters=True, pool_pre_ping=True, connect_args=args),
        session_config=AsyncSessionConfig(expire_on_commit=False),
        set_default_exception_handler=False,
    )


def connection_tls(database: Database) -> ssl.SSLContext | bool | None:
    mode, ca = database.ssl_mode, database.ssl_ca_file
    if mode == "verify-full" or ca is not None:
        return ssl.create_default_context(cafile=str(ca) if ca is not None else None)
    return False if mode == "disable" else None
