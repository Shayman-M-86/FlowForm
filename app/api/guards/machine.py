"""Machine client guard: routes only a trusted machine may call, never a user.

A "machine client" is an Auth0 machine-to-machine (M2M) application. It
authenticates with the client-credentials grant and gets an access token that
names the application (``azp``) instead of a person. FlowForm trusts exactly
one: the client the Auth0 Post-Login Action uses to call user provisioning
(``settings.flowform.auth0.provisioning_client_id``).

Routes declare the scope they need through ``opt``::

    @post("/provision", opt={"scope": "users:provision"})

A request passes only when all of these hold:

- a machine client is configured (unset: every request is refused);
- the token came from the client-credentials grant (``gty``), so user tokens
  are refused even when they carry the scope;
- the token was issued to the configured client (``azp``);
- the token's ``scope`` claim includes the route's scope.

A guarded route without ``scope`` fails with a server error instead of
becoming open.
"""

from litestar.connection import ASGIConnection
from litestar.exceptions import PermissionDeniedException
from litestar.handlers import BaseRouteHandler

from app.api.middleware.authentication import MACHINE_GRANT


def require_machine_scope(connection: ASGIConnection, handler: BaseRouteHandler) -> None:
    """Litestar guard entry point. Delegates to the configured instance in
    application state, built by ``create_app`` with the provisioning client ID."""
    guard: MachineClientGuard = connection.app.state.machine_client_guard
    guard(connection, handler)


class MachineClientGuard:
    """Admits only the one configured machine client, with the route's scope."""

    def __init__(self, client_id: str | None) -> None:
        self.client_id = client_id

    def __call__(self, connection: ASGIConnection, handler: BaseRouteHandler) -> None:
        required_scope: str = handler.opt["scope"]  # KeyError (500) if undeclared
        claims = connection.auth
        allowed = (
            self.client_id is not None
            and claims.get("gty") == MACHINE_GRANT
            and claims.get("azp") == self.client_id
            and required_scope in str(claims.get("scope", "")).split()
        )
        if not allowed:
            raise PermissionDeniedException()
