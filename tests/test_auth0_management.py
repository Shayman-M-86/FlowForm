"""The Auth0 Management API integration: real SDK requests against a mock
transport, the async token, and provider failures as application errors."""

import asyncio
import json

import httpx
import pytest
from auth0.management import AsyncTokenProvider

from app.core.settings import Settings
from app.integrations.auth0.errors import (
    AccountChangeRejectedError,
    AccountChangeUnsupportedError,
    AccountManagementMisconfiguredError,
    AccountManagementNotConfiguredError,
    IdentityConflictError,
    IdentityNotFoundError,
    IdentityProviderBusyError,
    IdentityProviderUnavailableError,
)
from app.integrations.auth0.management import IdentityEmail, create_auth0_management
from app.models.schema.types import Auth0UserId

USER: Auth0UserId = "auth0|ann"


def settings(health_settings, **management) -> Settings:
    values: dict = {
        **health_settings,
        "_env_file": None,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": "sqlite+aiosqlite:///:memory:",
        **management,
    }
    return Settings(**values)


@pytest.fixture
def auth0(monkeypatch, health_settings):
    """``(management, requests, respond)``: a configured client whose requests
    are recorded and answered by ``respond(request) -> httpx.Response``."""
    requests: list[httpx.Request] = []
    responder: dict = {"respond": lambda request: httpx.Response(200, json={})}

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return responder["respond"](request)

    async def get_token(self):
        return await responder["token"]()

    async def token():
        return "m2m-token"

    responder["token"] = token
    monkeypatch.setattr(AsyncTokenProvider, "get_token", get_token)
    configured = settings(
        health_settings,
        auth0_management_client_id="client",
        auth0_management_client_secret="secret",
        auth0_management_domain="tenant.au.auth0.com",
    )
    management = create_auth0_management(configured, httpx.AsyncClient(transport=httpx.MockTransport(handle)))

    def respond(function=None, *, token=None):
        """Answer API requests with ``function``, or token requests with ``token``."""
        responder.update({key: value for key, value in (("respond", function), ("token", token)) if value is not None})

    return management, requests, respond


def body(request: httpx.Request) -> dict:
    return json.loads(request.content) if request.content else {}


def test_operations_send_the_management_api_requests(auth0):
    management, requests, respond = auth0
    answers = {
        "/api/v2/tickets/password-change": {"ticket": "https://tenant/ticket"},
        "/api/v2/jobs/verification-email": {"status": "pending", "type": "verification_email", "id": "job_1"},
    }
    respond(lambda request: httpx.Response(200, json=answers.get(request.url.path, {})))

    async def main():
        await management.update_profile(USER, name="Ann", picture="https://img/a.png")
        await management.change_email(USER, "new@x.io")
        await management.change_username(USER, "ann")
        assert await management.password_change_url(USER) == "https://tenant/ticket"
        await management.remove_mfa_authenticators(USER)
        await management.send_verification_email(USER)
        await management.delete_user(USER)

    asyncio.run(main())
    sent = [(request.method, request.url.path, body(request)) for request in requests]
    assert sent == [
        ("PATCH", "/api/v2/users/auth0|ann", {"name": "Ann", "picture": "https://img/a.png"}),
        ("PATCH", "/api/v2/users/auth0|ann", {"email": "new@x.io", "verify_email": True}),
        ("PATCH", "/api/v2/users/auth0|ann", {"username": "ann"}),
        ("POST", "/api/v2/tickets/password-change", {"user_id": "auth0|ann"}),
        ("DELETE", "/api/v2/users/auth0|ann/authenticators", {}),
        ("POST", "/api/v2/jobs/verification-email", {"user_id": "auth0|ann"}),
        ("DELETE", "/api/v2/users/auth0|ann", {}),
    ]
    assert {request.url.host for request in requests} == {"tenant.au.auth0.com"}
    assert {request.headers["authorization"] for request in requests} == {"Bearer m2m-token"}


def test_the_email_is_read_with_its_verification(auth0):
    management, requests, respond = auth0
    respond(lambda request: httpx.Response(200, json={"email": "Ann@X.io", "email_verified": True}))
    assert asyncio.run(management.get_email(USER)) == IdentityEmail("Ann@X.io", verified=True)
    assert requests[0].url.params["fields"] == "email,email_verified"


@pytest.mark.parametrize(
    "email,verified,updated",
    [("ANN@x.io", False, True), ("ann@x.io", True, False), ("another@x.io", False, False), (None, False, False)],
)
def test_a_proof_only_verifies_the_same_unverified_address(auth0, email, verified, updated):
    management, requests, respond = auth0
    respond(lambda request: httpx.Response(200, json={"email": email, "email_verified": verified}))
    asyncio.run(management.mark_email_verified(USER, "ann@x.io"))
    assert [request.method for request in requests] == (["GET", "PATCH"] if updated else ["GET"])
    if updated:
        assert body(requests[-1]) == {"email_verified": True}


@pytest.mark.parametrize("failure", ["GET", "PATCH"])
def test_mirroring_a_proof_logs_provider_failures(auth0, caplog, failure):
    management, requests, respond = auth0

    def answer(request):
        if request.method == failure:
            return httpx.Response(503, json={"message": "Unavailable"})
        return httpx.Response(200, json={"email": "ann@x.io", "email_verified": False})

    respond(answer)
    asyncio.run(management.mark_email_verified(USER, "ann@x.io"))
    assert requests[-1].method == failure
    assert "FlowForm's record stands" in caplog.text


def test_mirroring_a_proof_without_credentials_only_logs(health_settings, caplog):
    management = create_auth0_management(settings(health_settings), httpx.AsyncClient())
    asyncio.run(management.mark_email_verified(USER, "ann@x.io"))
    assert "FlowForm's record stands" in caplog.text


@pytest.mark.parametrize(
    "status,payload,error",
    [
        (400, {"message": "The user's main connection does not support this operation."}, AccountChangeUnsupportedError),
        (400, {"message": "Cannot update email for non-database user"}, AccountChangeUnsupportedError),
        (400, {"message": "Payload validation error"}, AccountChangeRejectedError),
        (401, {"message": "Invalid token"}, AccountManagementMisconfiguredError),
        (403, {"message": "Insufficient scope"}, AccountManagementMisconfiguredError),
        (404, {"message": "The user does not exist."}, IdentityNotFoundError),
        (409, {"message": "The specified new email already exists"}, IdentityConflictError),
        (429, {"message": "Too Many Requests"}, IdentityProviderBusyError),
        (503, {"message": "Service unavailable"}, IdentityProviderUnavailableError),
        (500, "not json", IdentityProviderUnavailableError),
    ],
)
def test_provider_failures_are_application_errors_without_retrying(auth0, status, payload, error):
    management, requests, respond = auth0
    respond(lambda request: httpx.Response(status, json=payload, headers={"Retry-After": "60"}))
    with pytest.raises(error):
        asyncio.run(management.change_email(USER, "new@x.io"))
    assert len(requests) == 1


def test_an_unreachable_provider_is_unavailable(auth0):
    management, _, respond = auth0

    def refuse(request):
        raise httpx.ConnectError("refused")

    respond(refuse)
    with pytest.raises(IdentityProviderUnavailableError):
        asyncio.run(management.send_verification_email(USER))


@pytest.mark.parametrize(
    "status,error", [(401, AccountManagementMisconfiguredError), (429, IdentityProviderBusyError), (502, IdentityProviderUnavailableError)]
)
def test_a_refused_token_request_is_an_application_error(auth0, status, error):
    management, requests, respond = auth0

    async def refuse():
        request = httpx.Request("POST", "https://tenant.au.auth0.com/oauth/token")
        raise httpx.HTTPStatusError("token", request=request, response=httpx.Response(status, request=request))

    respond(token=refuse)
    with pytest.raises(error):
        asyncio.run(management.get_email(USER))
    assert requests == []


def test_deleting_an_identity_already_gone_succeeds(auth0):
    management, requests, respond = auth0
    respond(lambda request: httpx.Response(404, json={"message": "The user does not exist."}))
    asyncio.run(management.delete_user(USER))
    assert len(requests) == 1


def test_without_credentials_every_operation_is_unavailable(health_settings):
    management = create_auth0_management(settings(health_settings), httpx.AsyncClient())
    with pytest.raises(AccountManagementNotConfiguredError):
        asyncio.run(management.get_email(USER))


def test_the_issuer_host_is_the_default_management_domain(health_settings, monkeypatch):
    seen: list[str] = []
    real_init = AsyncTokenProvider.__init__

    def init(self, *, domain, **kwargs):
        seen.append(domain)
        real_init(self, domain=domain, **kwargs)

    monkeypatch.setattr(AsyncTokenProvider, "__init__", init)
    create_auth0_management(
        settings(health_settings, auth0_management_client_id="client", auth0_management_client_secret="secret"), httpx.AsyncClient()
    )
    assert seen == ["tenant.auth0.com"]


@pytest.mark.parametrize("credentials", [{"auth0_management_client_id": "client"}, {"auth0_management_client_secret": "secret"}])
def test_management_credentials_come_in_pairs(health_settings, credentials):
    with pytest.raises(ValueError, match="both"):
        settings(health_settings, **credentials)


def test_an_unreadable_answer_is_unavailable(auth0):
    management, _, respond = auth0
    respond(lambda request: httpx.Response(200, json={}))  # a job response lacks its id, status and type
    with pytest.raises(IdentityProviderUnavailableError):
        asyncio.run(management.send_verification_email(USER))
