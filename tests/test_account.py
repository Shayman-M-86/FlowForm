"""Account over HTTP (user-only routes, typed inputs, problem responses) and the
service's consistency rule: the local write, then Auth0, then the commit."""

import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.account.errors import AccountNotFoundError, AccountOwnsProjectsError
from app.features.account.schemas import (
    ChangeEmailRequest,
    ChangeUsernameRequest,
    EmailVerificationResponse,
    PasswordChangeTicketResponse,
    ProfileResponse,
    UpdateProfileRequest,
)
from app.features.account.services import account as account_module
from app.features.account.services.account import AccountService
from app.integrations.auth0.errors import (
    AccountChangeUnsupportedError,
    AccountManagementNotConfiguredError,
    IdentityConflictError,
    IdentityProviderBusyError,
    IdentityProviderUnavailableError,
)
from app.models.schema.types import UserId

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
PROFILE = ProfileResponse(id=ACTOR, email="ann@x.io", display_name="Ann", email_verified=True)

# (method, path, body, service method, response status)
OPERATIONS = [
    ("GET", "/account/profile", None, "get_profile", 200),
    ("PATCH", "/account/profile", {"nickname": "annie"}, "update_profile", 200),
    ("POST", "/account/change-email", {"email": "new@x.io"}, "change_email", 204),
    ("POST", "/account/change-username", {"username": "ann_1"}, "change_username", 204),
    ("POST", "/account/change-password", None, "change_password", 200),
    ("POST", "/account/clear-mfa", None, "clear_mfa", 204),
    ("POST", "/account/resend-verification", None, "resend_verification", 204),
    ("POST", "/account/check-verification", None, "check_verification", 200),
    ("DELETE", "/account", None, "delete_account", 204),
]
RESULTS: dict[str, Any] = {
    "get_profile": PROFILE,
    "update_profile": PROFILE,
    "change_password": PasswordChangeTicketResponse(ticket_url="https://tenant/ticket"),
    "check_verification": EmailVerificationResponse(email_verified=False),
}


@pytest.fixture
def calls(monkeypatch):
    recorded: list[tuple] = []
    for name in {operation[3] for operation in OPERATIONS}:

        async def method(self, session, user_id, *data, name=name):
            recorded.append((name, user_id, *data))
            return RESULTS.get(name)

        monkeypatch.setattr(AccountService, name, method)
    return recorded


@pytest.mark.parametrize("method,path,body,name,status", OPERATIONS)
def test_each_route_reaches_its_service_method_as_the_acting_user(feature_client, calls, method, path, body, name, status):
    response = feature_client.request(method, path, headers=HEADERS, json=body)
    assert response.status_code == status
    assert calls[0][:2] == (name, ACTOR)
    if name in RESULTS:
        assert response.json() == msgspec.to_builtins(RESULTS[name])


@pytest.mark.parametrize("method,path,body,name,status", OPERATIONS)
@pytest.mark.parametrize("authorization,expected", [(None, 401), ("Bearer machine", 403)])
def test_every_route_requires_a_user(feature_client, calls, method, path, body, name, status, authorization, expected):
    headers = {"Authorization": authorization} if authorization else {}
    assert feature_client.request(method, path, headers=headers, json=body).status_code == expected
    assert calls == []


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("PATCH", "/account/profile", {}),
        ("PATCH", "/account/profile", {"display_name": None}),
        ("PATCH", "/account/profile", {"picture": "http://insecure.example/a.png"}),
        ("PATCH", "/account/profile", {"email": "new@x.io"}),
        ("POST", "/account/change-email", {"email": "not-an-email"}),
        ("POST", "/account/change-username", {"username": "has space"}),
        ("POST", "/account/change-username", {"username": "x" * 129}),
    ],
)
def test_inputs_are_validated_at_the_boundary(feature_client, calls, method, path, body):
    assert feature_client.request(method, path, headers=HEADERS, json=body).status_code == 400
    assert calls == []


@pytest.mark.parametrize(
    "error,status",
    [
        (AccountNotFoundError, 404),
        (AccountOwnsProjectsError, 409),
        (IdentityConflictError, 409),
        (AccountChangeUnsupportedError, 422),
        (IdentityProviderBusyError, 503),
        (IdentityProviderUnavailableError, 503),
        (AccountManagementNotConfiguredError, 503),
    ],
)
def test_failures_map_to_problem_responses(feature_client, monkeypatch, error, status):
    async def fail(*args):
        raise error

    monkeypatch.setattr(AccountService, "change_email", fail)
    response = feature_client.post("/account/change-email", headers=HEADERS, json={"email": "new@x.io"})
    assert (response.status_code, response.json()["detail"]) == (status, error.detail)


# Service --------------------------------------------------------------------------


class Auth0:
    """Records Auth0 calls in the shared log; ``fail`` makes every call raise it."""

    def __init__(self, log: list[str], fail: Exception | None = None) -> None:
        self.log = log
        self.fail = fail

    def __getattr__(self, name):
        async def call(*args, **kwargs):
            self.log.append(f"auth0.{name}")
            if self.fail:
                raise self.fail
            return "https://tenant/ticket" if name == "password_change_url" else None

        return call


@pytest.fixture
def account(monkeypatch):
    """The user's row and a shared log of repository and Auth0 calls, in order."""
    state: dict = {
        "row": SimpleNamespace(id=ACTOR, auth0_user_id="auth0|ann", email="ann@x.io", display_name="Ann", email_verified=True),
        "owns_projects": False,
        "log": [],
    }

    async def get_account(session, user_id):
        return state["row"]

    async def owns_projects(session, user_id):
        return state["owns_projects"]

    def recorder(name):
        async def write(session, user_id, *args):
            state["log"].append(f"db.{name}")

        return write

    monkeypatch.setattr(account_module.repository, "get_account", get_account)
    monkeypatch.setattr(account_module.repository, "owns_projects", owns_projects)
    for name in ("set_display_name", "change_email", "delete_user"):
        monkeypatch.setattr(account_module.repository, name, recorder(name))
    return state


def service(state, fail: Exception | None = None) -> AccountService:
    return AccountService(Auth0(state["log"], fail))  # type: ignore[arg-type]


def run(coroutine):
    return asyncio.run(coroutine)


def test_an_email_change_writes_locally_then_in_auth0_inside_the_transaction(account, transaction):
    run(service(account).change_email(transaction, ACTOR, ChangeEmailRequest(email="New@X.io")))  # type: ignore[arg-type]
    assert account["log"] == ["db.change_email", "auth0.change_email"]
    assert transaction.outcome == "committed"


def test_an_auth0_failure_rolls_the_local_write_back(account, transaction):
    with pytest.raises(IdentityConflictError):
        run(service(account, IdentityConflictError()).change_email(transaction, ACTOR, ChangeEmailRequest(email="new@x.io")))  # type: ignore[arg-type]
    assert account["log"] == ["db.change_email", "auth0.change_email"]
    assert transaction.outcome == "rolled back"


def test_the_current_address_in_any_case_changes_nothing(account, transaction):
    run(service(account).change_email(transaction, ACTOR, ChangeEmailRequest(email="ANN@x.io")))  # type: ignore[arg-type]
    assert account["log"] == []


def test_a_profile_update_mirrors_only_the_display_name(account, transaction):
    run(service(account).update_profile(transaction, ACTOR, UpdateProfileRequest(nickname="annie")))  # type: ignore[arg-type]
    assert account["log"] == ["auth0.update_profile"]
    account["log"].clear()
    run(service(account).update_profile(transaction, ACTOR, UpdateProfileRequest(display_name="Ann B")))  # type: ignore[arg-type]
    assert account["log"] == ["db.set_display_name", "auth0.update_profile"]


def test_an_owner_of_a_project_cannot_delete_their_account(account, transaction):
    account["owns_projects"] = True
    with pytest.raises(AccountOwnsProjectsError):
        run(service(account).delete_account(transaction, ACTOR))  # type: ignore[arg-type]
    assert account["log"] == []


def test_deletion_removes_the_row_then_the_identity_before_committing(account, transaction):
    run(service(account).delete_account(transaction, ACTOR))  # type: ignore[arg-type]
    assert account["log"] == ["db.delete_user", "auth0.delete_user"]
    assert transaction.outcome == "committed"
    account["log"].clear()
    with pytest.raises(IdentityProviderUnavailableError):
        run(service(account, IdentityProviderUnavailableError()).delete_account(transaction, ACTOR))  # type: ignore[arg-type]
    assert transaction.outcome == "rolled back"


@pytest.mark.parametrize(
    "operation,expected",
    [
        (lambda s, t: s.change_username(t, ACTOR, ChangeUsernameRequest(username="ann")), "auth0.change_username"),
        (lambda s, t: s.change_password(t, ACTOR), "auth0.password_change_url"),
        (lambda s, t: s.clear_mfa(t, ACTOR), "auth0.remove_mfa_authenticators"),
        (lambda s, t: s.resend_verification(t, ACTOR), "auth0.send_verification_email"),
    ],
)
def test_auth0_only_operations_touch_nothing_local(account, transaction, operation, expected):
    run(operation(service(account), transaction))
    assert account["log"] == [expected]


def test_a_deleted_user_has_no_account(account, transaction):
    account["row"] = None
    with pytest.raises(AccountNotFoundError):
        run(service(account).get_profile(transaction, ACTOR))  # type: ignore[arg-type]
