"""Instantiation: settings and the categories of products the app consumes."""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import partial

import httpx
from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from litestar import Litestar
from litestar.config.cors import CORSConfig
from litestar.datastructures import State
from litestar.di import Provide
from litestar.logging.config import LoggingConfig
from litestar.middleware import DefineMiddleware
from litestar.plugins import PluginProtocol
from litestar.types import ExceptionHandlersMap

from app.api.errors import exception_handlers, log_exception, problem_details_plugin
from app.api.guards.permissions.guard import PermissionGuard
from app.api.middleware.authentication import Auth0AuthenticationMiddleware
from app.core.settings import Settings
from app.database.config import database_configs
from app.integrations.key_cache import key_cache_lifespan, provide_key_cache
from app.integrations.observability import configure_observability


class InstantiationCoordinator:
    """Instantiates the settings and builds each category of product for the app.

    Construction does no network I/O: Auth0 discovery and JWKS are fetched on
    first use. ``lifespan`` closes the clients built here on shutdown.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        # BaseSettings reads required fields from the environment at runtime.
        self.settings = settings if settings is not None else Settings()  # pyright: ignore[reportCallIssue]
        self.http = self.build_clients()
        self.core_db, self.response_db = database_configs(self.settings)
        self.telemetry_plugins, self.telemetry_lifespans = configure_observability(
            self.settings, [self.core_db.get_engine(), self.response_db.get_engine()]
        )

    def build_plugins(self) -> list[PluginProtocol]:
        return [
            SQLAlchemyPlugin(config=[self.core_db, self.response_db]),
            problem_details_plugin(),
            *self.telemetry_plugins,
        ]

    def build_lifespans(
        self,
    ) -> list[Callable[[Litestar], AbstractAsyncContextManager[None]]]:
        return [
            partial(lifespan, http=self.http),
            partial(key_cache_lifespan, settings=self.settings),
            *self.telemetry_lifespans,
        ]

    def build_dependencies(self) -> dict[str, Provide]:
        return {"key_cache": Provide(provide_key_cache, sync_to_thread=False)}

    def build_logging_config(self) -> LoggingConfig:
        return LoggingConfig(
            root={"handlers": ["queue_listener"], "level": self.settings.log_level},
            loggers={
                "litestar": {"propagate": True},
                "uvicorn": {"handlers": [], "propagate": True},
                "uvicorn.error": {"handlers": [], "propagate": True},
                "httpx": {"level": "WARNING"},
            },
            log_exceptions="always",
            # Expected outcomes stay quiet; failures log (see app/api/errors.py).
            exception_logging_handler=log_exception,
        )

    def build_exception_handlers(self) -> ExceptionHandlersMap:
        return exception_handlers()

    def build_cors_config(self) -> CORSConfig | None:
        if not self.settings.cors_origins:
            return None
        return CORSConfig(
            allow_origins=self.settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "FlowForm-Permission-Token",
            ],
            expose_headers=["FlowForm-Permission-Token"],
        )

    def build_clients(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=5, follow_redirects=False)

    def build_guards(self) -> dict[str, PermissionGuard]:
        # The plugin's cached session maker: guard sessions share its pool.
        return {
            "permission_guard": PermissionGuard(
                self.settings.permission_signing_secret,
                self.core_db.create_session_maker(),
            )
        }

    def build_state(self) -> State:
        return State(self.build_guards())

    def build_middlewares(self) -> list[DefineMiddleware]:
        return [
            DefineMiddleware(
                Auth0AuthenticationMiddleware,
                settings=self.settings,
                async_client=self.http,
            )
        ]


@asynccontextmanager
async def lifespan(app: Litestar, *, http: httpx.AsyncClient) -> AsyncGenerator[None]:
    """Own the shared HTTP client's lifetime: open at startup, close on shutdown.

    Failures propagate and stop startup. Database engines are owned by the
    SQLAlchemy plugin, which runs its own lifespan.
    """
    async with http:
        yield
