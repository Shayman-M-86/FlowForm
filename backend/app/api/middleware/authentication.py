"""Authentication: Auth0 access token -> FlowForm user ID on ``request.user``."""

# Zero-bootstrap authentication (docs/project-knowledge/backend/implementation/authentication.md): an Auth0
# Post-Login Action puts the FlowForm user UUID into every user access token, so
# no request translates an Auth0 identity into a user.
#
# - User token: ``request.user`` is the ``UserId`` from the configured claim. A
#   user token without a valid claim is refused (401).
# - Machine token (client credentials): ``request.user`` is None. Only routes
#   behind the machine client guard accept these.
#
# The verified claims are on ``request.auth`` either way.

from uuid import UUID

import httpx
from auth0_api_python import AuthServerUnavailableError, VerifyAccessTokenError
from auth0_api_python.errors import InvalidAuthSchemeError, MissingAuthorizationError
from litestar.connection import ASGIConnection
from litestar.exceptions import NotAuthorizedException
from litestar.handlers import HTTPRouteHandler
from litestar.middleware.authentication import (
    AbstractAuthenticationMiddleware,
    AuthenticationResult,
)
from litestar.openapi.spec import Reference, SecurityRequirement, SecurityScheme
from litestar.types import ASGIApp

from app.core.settings import Settings
from app.integrations.auth0.auth0 import create_auth0_client
from app.integrations.auth0.errors import IdentityProviderUnavailableError
from app.models.schema.types import UserId

BEARER_HEADERS = {"WWW-Authenticate": "Bearer"}
# Auth0's grant-type claim on client-credentials access tokens.
MACHINE_GRANT = "client-credentials"

# OpenAPI: the scheme every authenticated route documents. Routes declare nothing;
# security_for reads the same opts this middleware does.
BEARER_SCHEME = "BearerAuth"
SECURITY_SCHEMES: dict[str, SecurityScheme | Reference] = {
    BEARER_SCHEME: SecurityScheme(type="http", scheme="bearer", bearer_format="JWT", description="An Auth0 access token."),
}


def authenticates(handler: HTTPRouteHandler) -> bool:
    """Whether this middleware checks the route's requests (``exclude_from_auth`` opts out)."""
    return not handler.opt.get("exclude_from_auth")


def security_for(handler: HTTPRouteHandler) -> list[SecurityRequirement]:
    """The route's OpenAPI security: a bearer token required, optional (``optional_auth``), or none."""
    if not authenticates(handler):
        return []
    if handler.opt.get("optional_auth"):
        return [{BEARER_SCHEME: []}, {}]  # OpenAPI's empty requirement: no token is also accepted
    return [{BEARER_SCHEME: []}]


class Auth0AuthenticationMiddleware(AbstractAuthenticationMiddleware):
    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings,
        async_client: httpx.AsyncClient,
        exclude: str = r"^/schema(?:/|$)",
    ) -> None:
        super().__init__(app, exclude=exclude)
        self.user_id_claim = settings.flowform.auth0.user_id_claim
        self.auth0 = create_auth0_client(settings, async_client)

    async def authenticate_request(self, connection: ASGIConnection) -> AuthenticationResult:
        # Optional means absent credentials are allowed; supplied credentials
        # still pass every normal token check.
        if connection.route_handler.opt.get("optional_auth") and "authorization" not in connection.headers:
            return AuthenticationResult(user=None, auth={})
        try:
            claims = await self.auth0.verify_request(
                headers={"authorization": connection.headers.get("authorization", "")},
            )
        # An outage is not a bad token: report it as unavailable (503), not 401.
        # The SDK's outage error subclasses VerifyAccessTokenError, so it comes first.
        except AuthServerUnavailableError as exc:
            raise IdentityProviderUnavailableError from exc
        except (
            VerifyAccessTokenError,
            InvalidAuthSchemeError,
            MissingAuthorizationError,
        ):
            raise NotAuthorizedException(headers=BEARER_HEADERS) from None
        # verify_request checks signature, issuer, audience and expiry, not "sub".
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise NotAuthorizedException(headers=BEARER_HEADERS)
        if claims.get("gty") == MACHINE_GRANT:
            return AuthenticationResult(user=None, auth=claims)
        return AuthenticationResult(user=self.user_id(claims), auth=claims)

    def user_id(self, claims: dict) -> UserId:
        """The FlowForm user ID the Post-Login Action signed into the token."""
        value = claims.get(self.user_id_claim)
        try:
            return UserId(UUID(value))
        except TypeError, ValueError, AttributeError:
            raise NotAuthorizedException(headers=BEARER_HEADERS) from None
