"""Auth0 Management API: the operations FlowForm performs on a user's Auth0 identity.

Outbound calls with a machine-to-machine token of their own (audience
``https://{domain}/api/v2/``), unrelated to the user token the authentication
middleware verifies. The application's Auth0 client needs these Management API
permissions: ``read:users``, ``update:users``, ``delete:users``,
``create:user_tickets`` and ``delete:guardian_enrollments``.

Built on the official SDK's ``AsyncAuth0``. Its convenience wrapper,
``AsyncManagementClient``, fetches tokens with a synchronous HTTP client that
would block the event loop, so the token comes from ``AsyncTokenProvider``
instead; it is cached until shortly before it expires. Requests use the app's
shared HTTP client (its timeout, instrumentation and lifecycle).

Provider failures are application errors (``errors.py``). Mirroring an email
proof with ``mark_email_verified`` is best effort and logs failures instead.
"""

import logging
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import httpx
from auth0.management import AsyncAuth0, AsyncTokenProvider

from app.core.errors import ApplicationError
from app.core.settings import Settings
from app.integrations.auth0.errors import AccountManagementNotConfiguredError, IdentityNotFoundError, management_errors
from app.models.schema.types import Auth0UserId, Email

logger = logging.getLogger(__name__)

# No SDK retries: a user's request waits for these calls, and the SDK would wait
# out a 429's Retry-After or X-RateLimit-Reset for up to 60 seconds (and retries
# 409s too). A busy or failing provider answers 503 at once; the client retries.
MAX_RETRIES = 0


@dataclass(frozen=True)
class IdentityEmail:
    """The email address Auth0 holds for a user, and whether it is verified."""

    email: str | None
    verified: bool


class Auth0Management:
    """The account operations FlowForm performs in Auth0. ``api`` is None when no
    credentials are configured; operations then refuse with 503, except the
    best-effort ``mark_email_verified`` which logs the failure."""

    def __init__(self, api: AsyncAuth0 | None) -> None:
        self._api = api

    @property
    def api(self) -> AsyncAuth0:
        if self._api is None:
            raise AccountManagementNotConfiguredError
        return self._api

    async def update_profile(
        self, auth0_user_id: Auth0UserId, *, name: str | None = None, nickname: str | None = None, picture: str | None = None
    ) -> None:
        """Set the attributes given; those left None are unchanged."""
        fields: dict[str, Any] = {"name": name, "nickname": nickname, "picture": picture}
        with management_errors():
            await self.api.users.update(auth0_user_id, **{key: value for key, value in fields.items() if value is not None})

    async def change_email(self, auth0_user_id: Auth0UserId, email: str) -> None:
        """Auth0 marks the new address unverified and emails it a verification link."""
        with management_errors():
            await self.api.users.update(auth0_user_id, email=email, verify_email=True)

    async def change_username(self, auth0_user_id: Auth0UserId, username: str) -> None:
        with management_errors():
            await self.api.users.update(auth0_user_id, username=username)

    async def password_change_url(self, auth0_user_id: Auth0UserId) -> str:
        """A single-use URL of Auth0's hosted password-change page."""
        with management_errors():
            return (await self.api.tickets.change_password(user_id=auth0_user_id)).ticket

    async def remove_mfa_authenticators(self, auth0_user_id: Auth0UserId) -> None:
        with management_errors():
            await self.api.users.authenticators.delete_all(auth0_user_id)

    async def send_verification_email(self, auth0_user_id: Auth0UserId) -> None:
        with management_errors():
            await self.api.jobs.verification_email.create(user_id=auth0_user_id)

    async def get_email(self, auth0_user_id: Auth0UserId) -> IdentityEmail:
        with management_errors():
            user = await self.api.users.get(auth0_user_id, fields="email,email_verified", include_fields=True)
        return IdentityEmail(email=user.email, verified=user.email_verified is True)

    async def mark_email_verified(self, auth0_user_id: Auth0UserId, email: Email) -> None:
        """Best-effort mirror of a proven address, only while Auth0 holds that
        same address unverified. The caller has already committed the proof."""
        try:
            identity = await self.get_email(auth0_user_id)
            if not identity.verified and (identity.email or "").casefold() == email.casefold():
                with management_errors():
                    await self.api.users.update(auth0_user_id, email_verified=True)
        except ApplicationError:
            logger.warning("Could not mark a proven email verified in Auth0; FlowForm's record stands", exc_info=True)

    async def delete_user(self, auth0_user_id: Auth0UserId) -> None:
        """Idempotent: an identity already gone counts as deleted, so a retry can finish."""
        with suppress(IdentityNotFoundError), management_errors():
            await self.api.users.delete(auth0_user_id)


def create_auth0_management(settings: Settings, http: httpx.AsyncClient) -> Auth0Management:
    """Construction does no I/O: the first operation fetches the token."""
    if settings.auth0_management_client_id is None or settings.auth0_management_client_secret is None:
        return Auth0Management(None)
    domain = settings.auth0_management_domain or str(settings.auth0_issuer.host)
    tokens = AsyncTokenProvider(
        domain=domain,
        client_id=settings.auth0_management_client_id,
        client_secret=settings.auth0_management_client_secret.get_secret_value(),
    )
    # ``token`` is required but unused: ``async_token`` supplies every request's token.
    api = AsyncAuth0(tenant_domain=domain, token="", async_token=tokens.get_token, httpx_client=http, max_retries=MAX_RETRIES)
    return Auth0Management(api)
