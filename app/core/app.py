import httpx
from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from litestar import Litestar
from litestar.config.cors import CORSConfig
from litestar.datastructures import State
from litestar.exceptions import ImproperlyConfiguredException
from litestar.middleware import DefineMiddleware
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import ScalarRenderPlugin

from app.api.errors import problem_details_plugin
from app.api.security.authentication import Auth0AuthenticationMiddleware
from app.api.security.authorization import (
    Authorizer,
    PermissionResolver,
    attach_permission_token,
)
from app.api.security.tokens import PermissionTokens
from app.core.settings import Settings
from app.database.config import database_configs
from app.features.health.routes import router as health_router
from app.integrations.auth0 import create_auth0_client
from app.observability.logging import logging_config


def create_app(
    settings: Settings | None = None,
    *,
    permission_resolver: PermissionResolver | None = None,
) -> Litestar:
    # BaseSettings reads required fields from the environment at runtime.
    settings = settings if settings is not None else Settings()  # pyright: ignore[reportCallIssue]
    state = State({"settings": settings})
    if settings.app_mode == "api":
        if permission_resolver is None:
            raise ImproperlyConfiguredException(
                "API mode requires a permission resolver. Use health mode for infrastructure checks."
            )
        state.authorizer = Authorizer(
            PermissionTokens(settings.permission_signing_secret), permission_resolver
        )
    # Construction does no I/O. Discovery and JWKS are fetched on first use.
    auth0_http = httpx.AsyncClient(timeout=5, follow_redirects=False)
    return Litestar(
        route_handlers=[health_router],
        state=state,
        on_shutdown=[auth0_http.aclose],
        middleware=[
            DefineMiddleware(
                Auth0AuthenticationMiddleware,
                auth0=create_auth0_client(settings, auth0_http),
                exclude=r"^/schema(?:/|$)",
            )
        ],
        before_send=[attach_permission_token],
        cors_config=CORSConfig(
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "FlowForm-Permission-Token",
            ],
            expose_headers=["FlowForm-Permission-Token"],
        )
        if settings.cors_origins
        else None,
        plugins=[
            SQLAlchemyPlugin(config=database_configs(settings)),
            problem_details_plugin(),
        ],
        openapi_config=OpenAPIConfig(
            title="FlowForm API",
            version="0.1.0",
            render_plugins=[ScalarRenderPlugin()],
        ),
        logging_config=logging_config(settings),
    )
