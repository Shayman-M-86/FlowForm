"""Account invitations against real PostgreSQL: the invitee lists, accepts and
declines their invitations, by id or by the emailed token.

Skipped unless FLOWFORM_TEST_POSTGRES_URL names a disposable database, e.g.
postgresql+asyncpg://postgres:postgres@localhost:5432/flowform_test. The tests
create and drop the tables they use there.
"""

import asyncio
import os
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from auth0.management import AsyncAuth0
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.capabilities.email.service import EmailService
from app.features.account.errors import AlreadyMemberError, EmailNotVerifiedError, InvitationUnavailableError
from app.features.account.schemas import MembershipResponse
from app.features.account.services import invitations as service
from app.features.account.services.invitations import AccountInvitationService
from app.features.projects.schemas import SendInvitationRequest
from app.features.projects.services.invitations import InvitationService
from app.integrations.auth0.errors import IdentityProviderUnavailableError
from app.integrations.auth0.management import Auth0Management, IdentityEmail
from app.models.orm import CoreBase
from app.models.schema.types import InvitationId, ProjectId, ProjectRoleId, UserId
from tests.native_db import native_connection

URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")

TABLES = [CoreBase.metadata.tables[name] for name in ("users", "projects", "project_roles", "project_memberships", "project_invitations")]
OWNER, ANN, BOB, MEMBER = (UserId(uuid4()) for _ in range(4))
EDITOR_ROLE = ProjectRoleId(11)

SEED = [
    (
        "insert into users (id, auth0_user_id, email, display_name, email_verified) values"
        " (:owner, 'auth0|owner', 'owner@x.io', 'Olive', true),"
        " (:ann, 'auth0|ann', 'Ann@X.io', null, true),"
        " (:bob, 'auth0|bob', 'bob@x.io', null, false),"
        " (:member, 'auth0|member', 'member@x.io', null, true)"
    ),
    "insert into projects (id, name, slug) overriding system value values (1, 'Study', 'study')",
    "insert into project_roles (id, project_id, name, is_system_role) overriding system value values (10, 1, 'Owner', true), (11, 1, 'Editor', false)",
    "insert into project_memberships (user_id, project_id, role_id) values (:owner, 1, 10), (:member, 1, null)",
]


class Email:
    def __init__(self) -> None:
        self.tokens: list[str] = []

    async def send(self, **message):
        self.tokens.append(message["invite_url"].rsplit("/", 1)[1])


class Auth0(Auth0Management):
    """Stands in for the Management API: the address and verification Auth0 holds per user."""

    def __init__(self) -> None:
        super().__init__(cast(AsyncAuth0, SimpleNamespace(users=SimpleNamespace(update=self.update))))
        self.identities = {"auth0|bob": IdentityEmail("bob@x.io", verified=False)}
        self.marked: list[str] = []
        self.down = False

    async def get_email(self, auth0_user_id):
        if self.down:
            raise IdentityProviderUnavailableError
        return self.identities[auth0_user_id]

    async def update(self, auth0_user_id, **fields):
        self.marked.append(auth0_user_id)


def run(test):
    """Run ``test(db)`` on freshly seeded tables. ``db.invite(email)`` sends an
    invitation and returns ``(id, token)``; ``db.call(fn, *args)`` runs a
    service function in its own session; ``db.sql(query)`` runs a statement in
    its own transaction and returns one value."""

    async def main():
        assert URL is not None
        engine = create_async_engine(URL)
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all, tables=TABLES)
            await connection.run_sync(CoreBase.metadata.create_all, tables=TABLES)
            for statement in SEED:
                await connection.execute(text(statement), {"owner": OWNER, "ann": ANN, "bob": BOB, "member": MEMBER})
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        email = Email()
        sender = InvitationService(cast(EmailService, email), "https://app.flowform.test")
        auth0 = Auth0()
        invitations = AccountInvitationService(auth0)

        class Db:
            auth0: Auth0
            invitations: AccountInvitationService

            @staticmethod
            async def invite(address: str, role_id: ProjectRoleId | None = EDITOR_ROLE) -> tuple[InvitationId, str]:
                async with native_connection() as session:
                    sent = await sender.send_invitation(session, OWNER, ProjectId(1), SendInvitationRequest(email=address, role_id=role_id))
                return sent.id, email.tokens[-1]

            @staticmethod
            async def call(function, *args):
                async with native_connection() as session:
                    return await function(session, *args)

            @staticmethod
            async def sql(query: str, **parameters):
                async with sessions() as session, session.begin():
                    return await session.scalar(text(query), parameters)

        Db.auth0, Db.invitations = auth0, invitations
        try:
            await test(Db)
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(CoreBase.metadata.drop_all, tables=TABLES)
            await engine.dispose()

    asyncio.run(main())


def test_a_user_lists_the_pending_invitations_addressed_to_their_email_in_any_case():
    async def test(db):
        invitation_id, _ = await db.invite("ann@x.io")
        await db.invite("someone@x.io")
        [mine] = await db.call(db.invitations.list_invitations, ANN)
        assert (mine.id, mine.project_name, mine.role_id, mine.invited_by_name) == (invitation_id, "Study", EDITOR_ROLE, "Olive")

    run(test)


def test_accepting_or_declining_settles_the_invitation_once():
    async def test(db):
        invitation_id, _ = await db.invite("ann@x.io")
        membership = await db.call(db.invitations.accept_invitation, ANN, invitation_id)
        assert (membership.project_id, membership.role_id, membership.status) == (1, EDITOR_ROLE, "active")
        assert await db.sql("select status from project_invitations where id = :id", id=invitation_id) == "accepted"
        assert await db.sql("select accepted_by_user_id from project_invitations where id = :id", id=invitation_id) == ANN
        assert await db.call(db.invitations.list_invitations, ANN) == []
        with pytest.raises(InvitationUnavailableError):
            await db.call(db.invitations.decline_invitation, ANN, invitation_id)

        # A member cannot be invited again. Remove the accepted membership before testing decline.
        await db.sql("DELETE FROM project_memberships WHERE id = :id RETURNING id", id=membership.id)
        invitation_id, _ = await db.invite("ann@x.io")
        await db.call(db.invitations.decline_invitation, ANN, invitation_id)
        assert await db.sql("select status from project_invitations where id = :id", id=invitation_id) == "declined"
        with pytest.raises(InvitationUnavailableError):
            await db.call(db.invitations.accept_invitation, ANN, invitation_id)

    run(test)


def test_another_users_invitation_or_a_missing_one_is_unavailable_and_the_inbox_needs_a_verified_email():
    async def test(db):
        invitation_id, _ = await db.invite("someone@x.io")
        for operation in (db.invitations.accept_invitation, db.invitations.decline_invitation):
            for missing in (invitation_id, InvitationId(999)):
                with pytest.raises(InvitationUnavailableError):
                    await db.call(operation, ANN, missing)
        assert await db.sql("select status from project_invitations where id = :id", id=invitation_id) == "pending"

        invitation_id, _ = await db.invite("bob@x.io")
        for operation, args in [
            (db.invitations.list_invitations, []),
            (db.invitations.accept_invitation, [invitation_id]),
            (db.invitations.decline_invitation, [invitation_id]),
        ]:
            with pytest.raises(EmailNotVerifiedError):
                await db.call(operation, BOB, *args)
        assert await db.sql("select status from project_invitations where id = :id", id=invitation_id) == "pending"

    run(test)


def test_a_member_accepting_is_refused_and_the_invitation_stays_pending():
    async def test(db):
        # Sending refuses members, so this one predates the membership.
        invitation_id = await db.sql(
            "insert into project_invitations (project_id, invited_email, token_hash) values (1, 'member@x.io', 'h') returning id"
        )
        with pytest.raises(AlreadyMemberError):
            await db.call(db.invitations.accept_invitation, MEMBER, invitation_id)
        assert await db.sql("select status from project_invitations where id = :id", id=invitation_id) == "pending"

    run(test)


def test_concurrent_accepts_make_one_membership():
    async def test(db):
        invitation_id, _ = await db.invite("ann@x.io")
        results = await asyncio.gather(*(db.call(db.invitations.accept_invitation, ANN, invitation_id) for _ in range(3)), return_exceptions=True)
        assert sorted(type(result).__name__ for result in results) == sorted(
            [InvitationUnavailableError.__name__] * 2 + [MembershipResponse.__name__]
        )
        assert await db.sql("select count(*) from project_memberships where user_id = :ann", ann=ANN) == 1

    run(test)


def test_the_token_previews_the_invitation_and_accepts_it_for_an_unverified_user():
    async def test(db):
        invitation_id, token = await db.invite("bob@x.io")
        preview = await db.call(service.preview_invitation, token)
        assert (preview.email, preview.project_name, preview.invited_by_name, preview.status) == ("bob@x.io", "Study", "Olive", "pending")
        membership = await db.call(db.invitations.accept_invitation_by_token, BOB, token)
        assert membership.role_id == EDITOR_ROLE
        assert await db.sql("select email_verified from users where id = :bob", bob=BOB) is True
        assert db.auth0.marked == ["auth0|bob"]
        assert (await db.call(service.preview_invitation, token)).status == "accepted"
        assert [invitation.id for invitation in await db.call(db.invitations.list_invitations, BOB)] == []
        with pytest.raises(InvitationUnavailableError):
            await db.call(db.invitations.decline_invitation, BOB, invitation_id)

    run(test)


def test_a_token_is_unavailable_when_unknown_or_addressed_to_someone_else():
    async def test(db):
        _, token = await db.invite("bob@x.io")
        with pytest.raises(InvitationUnavailableError):
            await db.call(service.preview_invitation, "unknown-token")
        for user, attempt in ((ANN, token), (BOB, "unknown-token")):
            with pytest.raises(InvitationUnavailableError):
                await db.call(db.invitations.accept_invitation_by_token, user, attempt)
        assert await db.sql("select email_verified from users where id = :bob", bob=BOB) is False

    run(test)


def test_auth0_verifies_the_inbox_only_for_the_same_address():
    async def test(db):
        invitation_id, _ = await db.invite("bob@x.io")
        db.auth0.identities["auth0|bob"] = IdentityEmail("bob@elsewhere.io", verified=True)
        with pytest.raises(EmailNotVerifiedError):
            await db.call(db.invitations.list_invitations, BOB)
        assert await db.sql("select email_verified from users where id = :bob", bob=BOB) is False
        db.auth0.identities["auth0|bob"] = IdentityEmail("BOB@x.io", verified=True)
        assert [invitation.id for invitation in await db.call(db.invitations.list_invitations, BOB)] == [invitation_id]
        assert await db.sql("select email_verified from users where id = :bob", bob=BOB) is True

    run(test)


@pytest.mark.parametrize(
    "identity,down",
    [(IdentityEmail("bob@elsewhere.io", verified=False), False), (IdentityEmail("bob@x.io", verified=False), True)],
    ids=["auth0 holds another address", "auth0 unavailable"],
)
def test_a_token_accept_stands_when_auth0_is_not_told(identity, down):
    async def test(db):
        _, token = await db.invite("bob@x.io")
        db.auth0.identities["auth0|bob"], db.auth0.down = identity, down
        assert (await db.call(db.invitations.accept_invitation_by_token, BOB, token)).role_id == EDITOR_ROLE
        assert await db.sql("select email_verified from users where id = :bob", bob=BOB) is True
        assert db.auth0.marked == []

    run(test)
