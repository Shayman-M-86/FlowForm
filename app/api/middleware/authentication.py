"""Authentication: Auth0 access token -> verified subject on ``request.user``."""

import httpx
from auth0_api_python import VerifyAccessTokenError
from auth0_api_python.errors import InvalidAuthSchemeError, MissingAuthorizationError
from litestar.connection import ASGIConnection
from litestar.exceptions import NotAuthorizedException
from litestar.middleware.authentication import (
    AbstractAuthenticationMiddleware,
    AuthenticationResult,
)
from litestar.types import ASGIApp

from app.core.settings import Settings
from app.integrations.auth0.auth0 import create_auth0_client

BEARER_HEADERS = {"WWW-Authenticate": "Bearer"}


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
        self.settings = settings
        self.auth0 = create_auth0_client(settings, async_client)

    async def authenticate_request(
        self, connection: ASGIConnection
    ) -> AuthenticationResult:
        try:
            claims = await self.auth0.verify_request(
                headers={"authorization": connection.headers.get("authorization", "")},
            )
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
        return AuthenticationResult(user=subject, auth=claims)
