"""Account and invitation workflows verify the same address and preserve token proofs."""

import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.features.account.service import AccountService
from app.features.account_invitations import service as invitations
from app.features.account_invitations.errors import EmailNotVerifiedError, InvitationNotFoundError
from app.features.account_invitations.service import AccountInvitationService
from app.integrations.auth0.errors import IdentityProviderUnavailableError
from app.integrations.auth0.management import Auth0Management, IdentityEmail
from app.models.schema.types import InvitationId, UserId
from app.repositories import users

USER = UserId(UUID(int=7))
INVITATION = InvitationId(9)
MEMBERSHIP = object()


class Auth0(Auth0Management):
    def __init__(self, identity: IdentityEmail | None = None, *, down: bool = False, mark_down: bool = False) -> None:
        super().__init__(SimpleNamespace(users=SimpleNamespace(update=self.update)))  # type: ignore[arg-type]
        self.identity = identity or IdentityEmail(None, verified=False)
        self.down = down
        self.mark_down = mark_down
        self.calls: list[tuple] = []
        self.transaction = None

    async def get_email(self, auth0_user_id):
        self.calls.append(("get_email", auth0_user_id))
        if self.transaction is not None:
            assert self.transaction.outcome == "committed"
        if self.down:
            raise IdentityProviderUnavailableError
        return self.identity

    async def update(self, auth0_user_id, **fields):
        self.calls.append(("mark", auth0_user_id))
        if self.mark_down:
            raise IdentityProviderUnavailableError


@pytest.fixture
def stored(monkeypatch):
    state: dict = {
        "row": SimpleNamespace(auth0_user_id="auth0|ann", email="Ann@X.io", email_verified=False),
        "recorded": [],
        "accessed": [],
        "invited_email": "ann@x.io",
    }

    async def get_identity(session, user_id):
        return state["row"]

    async def set_email_verified(session, user_id, email):
        state["recorded"].append(email)
        state["row"].email_verified = True

    async def list_pending(session, email):
        state["accessed"].append(email)
        return []

    async def accept_pending(session, user_id, email, invitation_id):
        state["accessed"].append(email)
        if email.lower() != state["invited_email"].lower():
            return None
        return SimpleNamespace(project_id=1, role_id=None)

    async def insert_membership(session, user_id, invitation):
        return MEMBERSHIP

    async def decline_pending(session, email, invitation_id):
        state["accessed"].append(email)
        return True

    async def find_by_token(session, token_hash):
        return INVITATION

    async def get_status(session, email, invitation_id):
        return None

    monkeypatch.setattr(users, "get_identity", get_identity)
    monkeypatch.setattr(users, "set_email_verified", set_email_verified)
    for function in (list_pending, accept_pending, insert_membership, decline_pending, find_by_token, get_status):
        monkeypatch.setattr(invitations.repository, function.__name__, function)
    return state


@pytest.fixture(params=["account", "list_invitations", "accept_invitation", "decline_invitation"])
def verify(request, transaction):
    """Exercise the public workflows, including their verification gate."""

    def run(auth0):
        async def call():
            if request.param == "account":
                return (await AccountService(auth0).check_verification(transaction, USER)).email_verified
            args = [] if request.param == "list_invitations" else [INVITATION]
            try:
                await getattr(AccountInvitationService(auth0), request.param)(transaction, USER, *args)
            except EmailNotVerifiedError:
                return False
            return True

        return asyncio.run(call())

    return run


def test_flowforms_record_is_enough_without_asking_auth0(stored, verify):
    stored["row"].email_verified = True
    auth0 = Auth0()
    assert verify(auth0) is True
    assert auth0.calls == [] and stored["recorded"] == []


def test_auth0_vouching_for_the_same_address_in_any_case_is_recorded(stored, verify):
    auth0 = Auth0(IdentityEmail("ann@x.io", verified=True))
    assert verify(auth0) is True
    assert stored["recorded"] == ["Ann@X.io"]
    assert verify(auth0) is True
    assert len(auth0.calls) == 1


@pytest.mark.parametrize(
    "identity",
    [IdentityEmail("ann@x.io", verified=False), IdentityEmail("ann@elsewhere.io", verified=True), IdentityEmail(None, verified=True)],
    ids=["unverified", "another address verified", "no address"],
)
def test_no_invitation_is_accessed_without_verifying_the_same_address(stored, verify, identity):
    assert verify(Auth0(identity)) is False
    assert stored["recorded"] == [] and stored["accessed"] == []


def test_verification_can_be_retried_immediately(stored, verify):
    auth0 = Auth0(IdentityEmail("ann@x.io", verified=False))
    assert verify(auth0) is False
    auth0.identity = IdentityEmail("ann@x.io", verified=True)
    assert verify(auth0) is True
    assert len(auth0.calls) == 2


def test_a_deleted_user_has_no_verified_address(stored, verify):
    stored["row"] = None
    auth0 = Auth0()
    assert verify(auth0) is False
    assert auth0.calls == [] and stored["accessed"] == []


def test_an_auth0_failure_propagates_without_accessing_invitations(stored, verify):
    with pytest.raises(IdentityProviderUnavailableError):
        verify(Auth0(down=True))
    assert stored["recorded"] == [] and stored["accessed"] == []


@pytest.mark.parametrize(
    "identity,marked",
    [
        (IdentityEmail("ann@x.io", verified=False), True),
        (IdentityEmail("ann@x.io", verified=True), False),
        (IdentityEmail("ann@elsewhere.io", verified=False), False),
    ],
    ids=["unverified there", "already verified there", "auth0 holds another address"],
)
def test_token_accept_records_proof_before_mirroring_the_same_address(stored, transaction, identity, marked):
    auth0 = Auth0(identity)
    auth0.transaction = transaction
    result = asyncio.run(AccountInvitationService(auth0).accept_invitation_by_token(transaction, USER, "token"))  # type: ignore[arg-type]
    assert result is MEMBERSHIP
    assert stored["recorded"] == ["Ann@X.io"]
    assert (("mark", "auth0|ann") in auth0.calls) is marked


@pytest.mark.parametrize("failure", ["lookup", "update"])
def test_token_accept_stands_when_auth0_cannot_be_told(stored, transaction, caplog, failure):
    auth0 = Auth0(IdentityEmail("ann@x.io", verified=False), down=failure == "lookup", mark_down=failure == "update")
    auth0.transaction = transaction
    result = asyncio.run(AccountInvitationService(auth0).accept_invitation_by_token(transaction, USER, "token"))  # type: ignore[arg-type]
    assert result is MEMBERSHIP and transaction.outcome == "committed"
    assert stored["recorded"] == ["Ann@X.io"]
    assert "FlowForm's record stands" in caplog.text


def test_another_addresses_token_does_not_verify_or_join(stored, transaction):
    stored["invited_email"] = "someone@elsewhere.io"
    auth0 = Auth0()
    with pytest.raises(InvitationNotFoundError):
        asyncio.run(AccountInvitationService(auth0).accept_invitation_by_token(transaction, USER, "token"))  # type: ignore[arg-type]
    assert stored["recorded"] == [] and auth0.calls == []
    assert transaction.outcome == "rolled back"
