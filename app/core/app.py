"""Application declaration using products built by InstantiationCoordinator."""

from litestar import Litestar
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import ScalarRenderPlugin

from app.api.errors import EXCEPTION_HANDLERS
from app.api.guards.permissions.before_send import attach_permission_token
from app.api.routers import routers
from app.core.container import InstantiationCoordinator
from app.core.settings import Settings


# flowcheck: ignore[FF-C-004] the composition root: wiring every product into the app is its one operation
def create_app(
    settings: Settings | None = None,
) -> Litestar:
    coordinator = InstantiationCoordinator(settings)
    return Litestar(
        route_handlers=routers,
        state=coordinator.build_state(),
        lifespan=coordinator.build_lifespans(),
        dependencies=coordinator.build_dependencies(),
        logging_config=coordinator.build_logging_config(),
        middleware=coordinator.build_middlewares(),
        exception_handlers=EXCEPTION_HANDLERS,
        before_send=[attach_permission_token],
        cors_config=coordinator.build_cors_config(),
        plugins=coordinator.build_plugins(),
        openapi_config=OpenAPIConfig(
            title="FlowForm API",
            version="0.1.0",
            render_plugins=[ScalarRenderPlugin()],
        ),
    )
