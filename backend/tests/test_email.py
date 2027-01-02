"""The email capability, with SES replaced by a stub at the aiobotocore boundary."""

import asyncio
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from jinja2 import UndefinedError
from litestar import Litestar, get
from litestar.di import NamedDependency
from litestar.testing import TestClient

from app.capabilities.email import service
from app.capabilities.email.api import EMAIL_DEPENDENCIES, email_lifespan
from app.capabilities.email.errors import EmailNotConfiguredError, EmailSendError
from app.capabilities.email.service import EmailService
from app.capabilities.email.worker import worker_email

INVITE = {
    "survey_name": "Feedback <b>",
    "survey_url": "https://flowform.test/respond#aBcdEFghIJklMNopQRst_w",
    "recipient_name": None,
    "expires_at": None,
}


class StubSES:
    def __init__(self, response=None, error=None):
        self.response = {"MessageId": "m-1"} if response is None else response
        self.error = error
        self.sent = []

    async def send_email(self, **request):
        if self.error:
            raise self.error
        self.sent.append(request)
        return self.response


def service_for(sender: str | None = "FlowForm <noreply@flowform.test>") -> EmailService:
    return EmailService(sender, "ap-southeast-2")


@pytest.fixture
def ses(monkeypatch):
    stub = StubSES()

    @asynccontextmanager
    async def create_client(name, region_name):
        assert (name, region_name) == ("sesv2", "ap-southeast-2")
        yield stub

    monkeypatch.setattr(service, "get_session", lambda: SimpleNamespace(create_client=create_client))
    return stub


async def send(email, **context):
    async with email.connected():
        return await email.send(to="alex@example.com", subject="Survey invitation", template="survey_invite", **(INVITE | context))


def test_sends_rendered_html_and_text(ses):
    assert asyncio.run(send(service_for())) == "m-1"
    [request] = ses.sent
    assert request["FromEmailAddress"] == "FlowForm <noreply@flowform.test>"
    assert request["Destination"] == {"ToAddresses": ["alex@example.com"]}
    body = request["Content"]["Simple"]["Body"]
    assert "Feedback &lt;b&gt;" in body["Html"]["Data"]  # HTML escaped
    assert "Feedback <b>" in body["Text"]["Data"]  # plain text is not
    assert "Hi there" in body["Text"]["Data"]


def test_disabled_refuses_to_send_and_opens_no_client(monkeypatch):
    monkeypatch.setattr(service, "get_session", lambda: pytest.fail("created an SES client"))
    with pytest.raises(EmailNotConfiguredError):
        asyncio.run(send(service_for(None)))


def test_missing_template_variable_is_an_error(ses):
    email = service_for()

    async def incomplete():
        async with email.connected():
            await email.send(to="alex@example.com", subject="s", template="survey_invite", survey_name="Feedback")

    with pytest.raises(UndefinedError):
        asyncio.run(incomplete())
    assert ses.sent == []


def test_provider_failure_and_missing_message_id_raise(ses):
    ses.error = ClientError({"Error": {"Code": "MessageRejected", "Message": "no"}}, "SendEmail")
    with pytest.raises(EmailSendError):
        asyncio.run(send(service_for()))
    ses.error, ses.response = None, {}
    with pytest.raises(EmailSendError):
        asyncio.run(send(service_for()))


def test_send_outside_connected_is_a_bug():
    with pytest.raises(RuntimeError):
        asyncio.run(service_for().send(to="a@example.com", subject="s", template="survey_invite", **INVITE))


def test_api_adapter_injects_the_open_service(ses):
    email = service_for()

    @get("/send", dependencies=EMAIL_DEPENDENCIES)
    async def handler(email: NamedDependency[EmailService]) -> str | None:
        return await email.send(to="alex@example.com", subject="s", template="survey_invite", **INVITE)

    with TestClient(Litestar([handler], lifespan=[partial(email_lifespan, email=email)])) as client:
        assert client.get("/send").text == "m-1"
    assert email.ses is None  # closed on shutdown


def test_worker_adapter_keeps_one_connection(ses):
    async def run():
        async with worker_email(service_for()) as email:
            return [await email.send(to="a@example.com", subject="s", template="survey_invite", **INVITE) for _ in range(2)]

    assert asyncio.run(run()) == ["m-1", "m-1"]
