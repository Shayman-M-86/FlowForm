"""``EmailService``: one instance per process, independent of any framework.

Construction does no I/O. ``connected()`` opens the SES client and keeps it
(with its connection pool) for the duration of the block: the API's lifespan
or a worker's main loop. Rendering is synchronous; only the SES request is
awaited.

``send`` returns SES's message ID once the message is submitted, and raises
otherwise: ``EmailNotConfiguredError`` when sending is disabled (no sender
configured), ``EmailSendError`` when SES refuses or cannot be reached. A caller
that records a send inside a transaction therefore never commits an unsent
email. A message ID means SES accepted the message, not that it was delivered.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self

from aiobotocore.session import get_session
from botocore.exceptions import BotoCoreError, ClientError
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from app.capabilities.email.errors import EmailNotConfiguredError, EmailSendError

if TYPE_CHECKING:
    from types_aiobotocore_sesv2 import SESV2Client


class EmailService:
    def __init__(self, sender: str | None, region: str) -> None:
        """``sender`` is the From address ("FlowForm <noreply@...>"); None disables sending."""
        self.sender = sender
        self.region = region
        # HTML is escaped; a variable a template uses but the caller did not
        # pass is an error, not an empty string.
        self.templates = Environment(
            loader=PackageLoader("app.capabilities.email"),
            autoescape=select_autoescape(["html"]),
            undefined=StrictUndefined,
        )
        self.ses: SESV2Client | None = None

    @property
    def enabled(self) -> bool:
        return self.sender is not None

    @asynccontextmanager
    async def connected(self) -> AsyncGenerator[Self]:
        """Hold an SES client open for the block. Disabled: no client is created."""
        if not self.enabled:
            yield self
            return
        # Credentials come from the AWS SDK's provider chain (environment,
        # instance or task role), not from FlowForm's settings.
        async with get_session().create_client("sesv2", region_name=self.region) as ses:
            self.ses = ses
            try:
                yield self
            finally:
                self.ses = None

    async def send(self, *, to: str, subject: str, template: str, **context: object) -> str:
        """Render ``templates/{template}.html`` and ``.txt`` with ``context`` and submit them to ``to``."""
        if self.sender is None:
            raise EmailNotConfiguredError
        if self.ses is None:
            raise RuntimeError("EmailService.send called outside connected()")
        html = self.templates.get_template(f"{template}.html").render(context)
        text = self.templates.get_template(f"{template}.txt").render(context)
        try:
            response = await self.ses.send_email(
                FromEmailAddress=self.sender,
                Destination={"ToAddresses": [to]},
                Content={
                    "Simple": {
                        "Subject": {"Data": subject, "Charset": "UTF-8"},
                        "Body": {"Html": {"Data": html, "Charset": "UTF-8"}, "Text": {"Data": text, "Charset": "UTF-8"}},
                    }
                },
            )
        except (BotoCoreError, ClientError) as error:
            raise EmailSendError(f"SES send_email failed for template {template!r}") from error
        message_id = response.get("MessageId")
        if not message_id:
            raise EmailSendError(f"SES accepted template {template!r} without a message ID")
        return message_id
