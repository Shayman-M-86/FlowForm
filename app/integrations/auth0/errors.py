"""Auth0 failures, in the application's terms, and the translation of Management
API failures into them.

A Management API failure means one of: the provider is down or busy (503, retry),
our own configuration is wrong (500), or the user's change is refused (409,
422). Provider payloads are logged by status and error code only: messages can
hold email addresses.
"""

import logging
from collections.abc import Generator
from contextlib import contextmanager

import httpx
from auth0.management.core.api_error import ApiError
from auth0.management.core.parse_error import ParsingError

from app.core.errors import ApplicationError, ConflictError, RejectedError, UnavailableError

logger = logging.getLogger(__name__)


class IdentityProviderUnavailableError(UnavailableError):
    """Auth0 could not be reached, or failed, to verify a token or manage an account."""

    detail = "The identity provider is unavailable."


class IdentityProviderBusyError(UnavailableError):
    """Auth0 rate-limited the Management API; the limit is shared by the whole tenant."""

    detail = "The identity provider is busy. Try again shortly."


class AccountManagementNotConfiguredError(UnavailableError):
    """No Management API credentials are configured."""

    detail = "Account management is not available."


class AccountManagementMisconfiguredError(ApplicationError):
    """Auth0 refused our Management API client, its credentials or its scopes."""


class IdentityNotFoundError(ApplicationError):
    """The user has no Auth0 identity, though FlowForm has their row."""


class IdentityConflictError(ConflictError):
    detail = "This email address or username is already in use."


class AccountChangeUnsupportedError(RejectedError):
    detail = "Your sign-in method does not support this change."


class AccountChangeRejectedError(RejectedError):
    detail = "The identity provider rejected this change."


# Management API responses by status; any other status means the provider failed.
API_ERRORS: dict[int, type[ApplicationError]] = {
    400: AccountChangeRejectedError,
    401: AccountManagementMisconfiguredError,
    403: AccountManagementMisconfiguredError,
    404: IdentityNotFoundError,
    409: IdentityConflictError,
    429: IdentityProviderBusyError,
}
# Client-credentials token responses: a refusal there is our client's configuration.
TOKEN_ERRORS: dict[int, type[ApplicationError]] = {
    400: AccountManagementMisconfiguredError,
    401: AccountManagementMisconfiguredError,
    403: AccountManagementMisconfiguredError,
    429: IdentityProviderBusyError,
}
# How Auth0 phrases a 400 for a change the user's connection cannot make, such
# as a password or email change for a social login. Matched case-insensitively.
UNSUPPORTED_PHRASES = ("does not support", "non-database", "not supported")


def api_error(error: ApiError) -> ApplicationError:
    body = error.body if isinstance(error.body, dict) else {}
    logger.warning("Auth0 Management API call failed (HTTP %s, error code %s)", error.status_code, body.get("errorCode"))
    message = str(body.get("message", "")).casefold()
    if error.status_code == 400 and any(phrase in message for phrase in UNSUPPORTED_PHRASES):
        return AccountChangeUnsupportedError()
    return API_ERRORS.get(error.status_code or 0, IdentityProviderUnavailableError)()


@contextmanager
def management_errors() -> Generator[None]:
    """Raise any Management API failure, token request included, as an application error."""
    try:
        yield
    except ApiError as error:
        raise api_error(error) from error
    except httpx.HTTPStatusError as error:
        logger.warning("Auth0 Management API token request failed (HTTP %s)", error.response.status_code)
        raise TOKEN_ERRORS.get(error.response.status_code, IdentityProviderUnavailableError)() from error
    except (httpx.HTTPError, ParsingError) as error:
        logger.warning("Auth0 Management API unreachable or answered unreadably: %s", type(error).__name__)
        raise IdentityProviderUnavailableError from error
