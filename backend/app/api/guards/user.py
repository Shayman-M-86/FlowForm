"""User-only operations require the user identity established by authentication."""

from litestar.connection import ASGIConnection
from litestar.exceptions import PermissionDeniedException
from litestar.handlers import BaseRouteHandler


def require_user(connection: ASGIConnection, handler: BaseRouteHandler) -> None:
    if connection.user is None:
        raise PermissionDeniedException()


def require_optional_user(connection: ASGIConnection, handler: BaseRouteHandler) -> None:
    """Allow an anonymous respondent or a person, never a machine token."""
    if connection.auth and connection.user is None:
        raise PermissionDeniedException()
