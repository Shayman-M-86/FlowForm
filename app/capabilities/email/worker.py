"""The worker adapter: a scaffold until FlowForm has background workers.

TODO(workers): shape this once the worker runtime exists (its entry point,
how jobs reach it, how it shuts down). What is already fixed is the contract:
the worker's own entry point constructs one ``EmailService`` at startup, as
``create_app`` does for the API, and keeps it connected for its whole run,
never per job:

    email = EmailService(settings.flowform.email.from_address, settings.flowform.aws.region)
    async with worker_email(email):
        await consume_jobs(email)
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from app.capabilities.email.service import EmailService


# flowcheck: ignore[FF-R8-001] scaffold: no worker exists yet (TODO(workers))
@asynccontextmanager
async def worker_email(email: EmailService) -> AsyncGenerator[EmailService]:
    async with email.connected():
        yield email
