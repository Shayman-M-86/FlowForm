"""Account and invitation workflows verify the same address and preserve token proofs."""

import asyncio
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from auth0.management import AsyncAuth0

from app.features.account.errors import EmailNotVerifiedError, InvitationUnavailableError
from app.features.account.services import invitations
from app.features.account.services.account import AccountService
from app.features.account.services.invitations import AccountInvitationService
from app.integrations.auth0.errors import IdentityProviderUnavailableError
from app.integrations.auth0.management import Auth0Management, IdentityEmail
from app.models.schema.types import InvitationId, UserId
from app.repositories import users
from tests.conftest import Transaction, connection

USER = UserId(UUID(int=7))
INVITATION = InvitationId(9)
MEMBERSHIP = object()
WORKFLOWS = ["account", "list_invitations", "accept_invitation", "decline_invitation"]


class Auth0(Auth0Management):
    def __init__(self, identity: IdentityEmail | None = None, *, down: bool = False, mark_down: bool = False) -> None:
        super().__init__(cast(AsyncAuth0, SimpleNamespace(users=SimpleNamespace(update=self.update))))
        self.identity = identity or IdentityEmail(None, verified=False)
        self.down = down
        self.mark_down = mark_down
        self.calls: list[tuple] = []
        self.transaction: Transaction | None = None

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
    state = SimpleNamespace()

    def reset(verified=False, row=True):
        state.row = SimpleNamespace(auth0_user_id="auth0|ann", email="Ann@X.io", email_verified=verified) if row else None
        state.recorded, state.accessed, state.invited_email = [], [], "ann@x.io"
        return state

    async def get_identity(session, user_id):
        return state.row

    async def set_email_verified(session, user_id, email):
        state.recorded.append(email)
        state.row.email_verified = True

    async def list_pending(session, email):
        state.accessed.append(email)
        return []

    async def accept_pending(session, user_id, email, invitation_id):
        state.accessed.append(email)
        return SimpleNamespace(project_id=1, role_id=None) if email.lower() == state.invited_email.lower() else None

    async def insert_membership(session, user_id, invitation):
        return MEMBERSHIP

    async def decline_pending(session, email, invitation_id):
        state.accessed.append(email)
        return True

    async def find_by_token(session, token_hash):
        return INVITATION

    monkeypatch.setattr(users, "get_identity", get_identity)
    monkeypatch.setattr(users, "set_email_verified", set_email_verified)
    for function in (list_pending, accept_pending, insert_membership, decline_pending, find_by_token):
        monkeypatch.setattr(invitations.repository, function.__name__, function)
    state.reset = reset
    return state


def verify(workflow: str, auth0: Auth0) -> bool:
    """Run a public workflow; whether it got past the verification gate."""

    async def call():
        if workflow == "account":
            return (await AccountService(auth0).check_verification(connection(Transaction()), USER)).email_verified
        args = [] if workflow == "list_invitations" else [INVITATION]
        try:
            await getattr(AccountInvitationService(auth0), workflow)(Transaction(), USER, *args)
        except EmailNotVerifiedError:
            return False
        return True

    return asyncio.run(call())


def test_flowforms_record_or_auth0_vouching_for_the_same_address_verifies(stored):
    for workflow in WORKFLOWS:
        stored.reset(verified=True)
        auth0 = Auth0()
        assert verify(workflow, auth0) is True
        assert auth0.calls == [] and stored.recorded == []

        stored.reset()
        auth0 = Auth0(IdentityEmail("ann@x.io", verified=True))
        assert verify(workflow, auth0) and verify(workflow, auth0)
        assert stored.recorded == ["Ann@X.io"] and len(auth0.calls) == 1, workflow


def test_nothing_is_accessed_without_verifying_the_same_address(stored):
    for workflow in WORKFLOWS:
        for identity in [
            IdentityEmail("ann@x.io", verified=False),
            IdentityEmail("ann@elsewhere.io", verified=True),
            IdentityEmail(None, verified=True),
        ]:
            stored.reset()
            assert verify(workflow, Auth0(identity)) is False
            assert stored.recorded == [] and stored.accessed == [], (workflow, identity)

        stored.reset(row=False)
        auth0 = Auth0()
        assert verify(workflow, auth0) is False
        assert auth0.calls == [] and stored.accessed == []

        stored.reset()
        with pytest.raises(IdentityProviderUnavailableError):
            verify(workflow, Auth0(down=True))
        assert stored.recorded == [] and stored.accessed == []

        stored.reset()
        auth0 = Auth0(IdentityEmail("ann@x.io", verified=False))
        assert verify(workflow, auth0) is False
        auth0.identity = IdentityEmail("ann@x.io", verified=True)
        assert verify(workflow, auth0) is True, "verification can be retried immediately"


def accept_by_token(auth0: Auth0, transaction: Transaction):
    auth0.transaction = transaction
    return asyncio.run(AccountInvitationService(auth0).accept_invitation_by_token(connection(transaction), USER, "token"))


def test_token_accept_records_proof_before_mirroring_the_same_address(stored, caplog):
    for identity, marked in [
        (IdentityEmail("ann@x.io", verified=False), True),
        (IdentityEmail("ann@x.io", verified=True), False),
        (IdentityEmail("ann@elsewhere.io", verified=False), False),
    ]:
        stored.reset()
        auth0 = Auth0(identity)
        assert accept_by_token(auth0, Transaction()) is MEMBERSHIP
        assert stored.recorded == ["Ann@X.io"]
        assert (("mark", "auth0|ann") in auth0.calls) is marked, identity

    for failure in ["lookup", "update"]:
        stored.reset()
        transaction = Transaction()
        auth0 = Auth0(IdentityEmail("ann@x.io", verified=False), down=failure == "lookup", mark_down=failure == "update")
        assert accept_by_token(auth0, transaction) is MEMBERSHIP and transaction.outcome == "committed"
        assert stored.recorded == ["Ann@X.io"]
    assert "FlowForm's record stands" in caplog.text


def test_another_addresses_token_does_not_verify_or_join(stored):
    stored.reset().invited_email = "someone@elsewhere.io"
    auth0, transaction = Auth0(), Transaction()
    with pytest.raises(InvitationUnavailableError):
        accept_by_token(auth0, transaction)
    assert stored.recorded == [] and auth0.calls == []
    assert transaction.outcome == "rolled back"
