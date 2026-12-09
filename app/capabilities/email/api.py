"""The Litestar adapter: how the API consumes ``EmailService``.

``create_app`` constructs the service (no I/O) and registers its lifespan:

    email = EmailService(settings.flowform.email.from_address, settings.flowform.aws.region)
    Litestar(..., lifespan=[partial(email_lifespan, email=email), ...])

A feature that sends email registers the dependency on its router and
receives the open service as ``email``:

    from app.capabilities.email.api import EMAIL_DEPENDENCIES
    from app.capabilities.email.service import EmailService

    router = Router(..., dependencies=EMAIL_DEPENDENCIES)

    async def invite(..., email: NamedDependency[EmailService]) -> ...:
        await email.send(to=..., subject=..., template="survey_invite", ...)
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from litestar import Litestar
from litestar.datastructures import State
from litestar.di import Provide

from app.capabilities.email.service import EmailService


class EmailState(State):
    """Typed view of the app state entry owned by this module."""

    email: EmailService


@asynccontextmanager
async def email_lifespan(app: Litestar, *, email: EmailService) -> AsyncGenerator[None]:
    """Open SES at startup, close it on shutdown, and expose the service in app state."""
    async with email.connected():
        app.state.email = email
        try:
            yield
        finally:
            del app.state.email


def provide_email(state: EmailState) -> EmailService:
    return state.email


EMAIL_DEPENDENCIES = {"email": Provide(provide_email, sync_to_thread=False)}
