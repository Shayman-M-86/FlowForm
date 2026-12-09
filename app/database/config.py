from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import override

from advanced_alchemy.config import AsyncSessionConfig
from advanced_alchemy.extensions.litestar import EngineConfig, SQLAlchemyAsyncConfig
from litestar import Litestar

from app.core.settings import Settings
from app.models.orm import CoreBase, ResponseBase


class DatabaseConfig(SQLAlchemyAsyncConfig):
    @override
    @asynccontextmanager
    async def lifespan(self, app: Litestar) -> AsyncGenerator[None]:
        try:
            async with super().lifespan(app):
                yield
        finally:
            # Advanced Alchemy 1.12 looks up the engine by its DI key on shutdown.
            # Dispose it here when the plugin stores it under a different state key.
            if self.engine_app_state_key != self.engine_dependency_key and self.engine_instance is not None:
                await self.engine_instance.dispose()


CORE_BIND_KEY = "core"
RESPONSE_BIND_KEY = "response"
# What a project's default response-store record points at: this deployment's
# own response database, by its binding (never credentials). Creating a project
# records it; it does not provision a database.
PLATFORM_RESPONSE_STORE = {"bind_key": RESPONSE_BIND_KEY}


def database_configs(settings: Settings) -> tuple[DatabaseConfig, DatabaseConfig]:
    core = DatabaseConfig(
        bind_key=CORE_BIND_KEY,
        connection_string=str(settings.database.core.url.get_secret_value()),
        engine_dependency_key="core_engine",
        session_dependency_key="core_session",
        metadata=CoreBase.metadata,
        engine_config=EngineConfig(hide_parameters=True, pool_pre_ping=True),
        session_config=AsyncSessionConfig(expire_on_commit=False),
        set_default_exception_handler=False,
    )
    response = DatabaseConfig(
        bind_key=RESPONSE_BIND_KEY,
        connection_string=str(settings.database.response.url.get_secret_value()),
        engine_dependency_key="response_engine",
        session_dependency_key="response_session",
        metadata=ResponseBase.metadata,
        # Bound in-flight writes before retention cleanup's drain interval.
        engine_config=EngineConfig(
            hide_parameters=True,
            pool_pre_ping=True,
            connect_args={"server_settings": {"statement_timeout": "30000", "lock_timeout": "10000"}}
            if settings.database.response.url.get_secret_value().scheme == "postgresql+asyncpg"
            else {},
        ),
        session_config=AsyncSessionConfig(expire_on_commit=False),
        set_default_exception_handler=False,
    )
    return core, response
