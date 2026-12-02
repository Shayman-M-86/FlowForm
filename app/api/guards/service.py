"""Service guard: routes called by another service, never by a user.

Routes declare the scope they need through ``opt``::

    @post("/provision", opt={"scope": "users:provision"})

A request passes only with an Auth0 client-credentials token issued to the
configured machine client and carrying that scope. User tokens are refused,
as is every machine token when no client is configured. A guarded route
without ``scope`` fails with a server error instead of becoming open.
"""

from litestar.connection import ASGIConnection
from litestar.exceptions import PermissionDeniedException
from litestar.handlers import BaseRouteHandler

from app.api.middleware.authentication import MACHINE_GRANT


def require_service_scope(connection: ASGIConnection, handler: BaseRouteHandler) -> None:
    service_guard: ServiceGuard = connection.app.state.service_guard
    service_guard(connection, handler)


class ServiceGuard:
    def __init__(self, client_id: str | None) -> None:
        self.client_id = client_id

    def __call__(self, connection: ASGIConnection, handler: BaseRouteHandler) -> None:
        scope: str = handler.opt["scope"]
        claims = connection.auth
        allowed = (
            self.client_id is not None
            and claims.get("gty") == MACHINE_GRANT
            and claims.get("azp") == self.client_id
            and scope in str(claims.get("scope", "")).split()
        )
        if not allowed:
            raise PermissionDeniedException()
