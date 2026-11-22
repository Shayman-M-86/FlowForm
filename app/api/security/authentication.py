"""Authentication: Auth0 access token -> verified subject on ``request.user``."""

from auth0_api_python import (
    ApiClient,
    VerifyAccessTokenError,
)
from auth0_api_python.errors import InvalidAuthSchemeError, MissingAuthorizationError
from litestar.connection import ASGIConnection
from litestar.exceptions import NotAuthorizedException
from litestar.middleware.authentication import (
    AbstractAuthenticationMiddleware,
    AuthenticationResult,
)
from litestar.types import ASGIApp

BEARER_HEADERS = {"WWW-Authenticate": "Bearer"}


class Auth0AuthenticationMiddleware(AbstractAuthenticationMiddleware):
    def __init__(self, app: ASGIApp, *, auth0: ApiClient, exclude: str) -> None:
        super().__init__(app, exclude=exclude)
        self.auth0 = auth0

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
