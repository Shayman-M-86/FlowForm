from app.core.errors import UnavailableError


class IdentityProviderUnavailableError(UnavailableError):
    """Auth0 could not be reached to verify an access token."""

    detail = "The identity provider is unavailable."
