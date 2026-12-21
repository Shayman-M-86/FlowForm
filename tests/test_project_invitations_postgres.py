"""Project invitations against real PostgreSQL: the sending rules, the
pending-email index and revocation all run in SQL.

Skipped unless FLOWFORM_TEST_POSTGRES_URL names a disposable database, e.g.
postgresql+asyncpg://postgres:postgres@localhost:5432/flowform_test. The tests
create and drop the tables they use there.
"""

import asyncio
import os
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.capabilities.email.errors import EmailSendError
from app.capabilities.email.service import EmailService
from app.features.projects.errors import (
    InvitationAlreadyPendingError,
    InvitationNotFoundError,
    InvitationNotRevocableError,
    InviteeAlreadyMemberError,
    OwnerRoleNotAssignableError,
    ProjectNotFoundError,
    ProjectRoleNotFoundError,
)
from app.features.projects.schemas import InvitationResponse, SendInvitationRequest
from app.features.projects.services.invitations import InvitationService
from app.models.orm import CoreBase
from app.models.schema.types import InvitationId, ProjectId, ProjectRoleId, UserId

URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")

TABLES = [CoreBase.metadata.tables[name] for name in ("users", "projects", "project_roles", "project_memberships", "project_invitations")]
ACTOR, MEMBER = UserId(uuid4()), UserId(uuid4())
OWNER_ROLE, EDITOR_ROLE, OTHER_PROJECT_ROLE = ProjectRoleId(10), ProjectRoleId(11), ProjectRoleId(20)


class Email:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.fail = False

    async def send(self, **message):
        if self.fail:
            raise EmailSendError
        self.sent.append(message)


SEED = [
    (
        "insert into users (id, auth0_user_id, email, display_name, email_verified)"
        " values (:actor, 'auth0|actor', 'actor@x.io', 'Actor', true), (:member, 'auth0|member', 'Member@X.io', null, true)"
    ),
    "insert into projects (id, name, slug) overriding system value values (1, 'Study', 'study'), (2, 'Other', 'other')",
    (
        "insert into project_roles (id, project_id, name, is_system_role) overriding system value"
        " values (10, 1, 'Owner', true), (11, 1, 'Editor', false), (20, 2, 'Editor', false)"
    ),
    "insert into project_memberships (user_id, project_id, role_id) values (:actor, 1, 10), (:member, 1, 11)",
]


def run(test):
    """Run ``test(email, send, revoke, list_pending)`` on freshly seeded tables."""

    async def main():
        assert URL is not None
        engine = create_async_engine(URL)
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all, tables=TABLES)
            await connection.run_sync(CoreBase.metadata.create_all, tables=TABLES)
            for statement in SEED:
                await connection.execute(text(statement), {"actor": ACTOR, "member": MEMBER})
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        email = Email()
        service = InvitationService(cast(EmailService, email), "https://app.flowform.test")

        async def send(project_id: int = 1, **fields):
            async with sessions() as session:
                return await service.send_invitation(session, ACTOR, ProjectId(project_id), SendInvitationRequest(**fields))

        async def revoke(project_id: int, invitation_id: int):
            async with sessions() as session:
                await service.revoke_invitation(session, ProjectId(project_id), InvitationId(invitation_id))

        async def list_pending(project_id: int = 1):
            async with sessions() as session:
                return await service.list_invitations(session, ProjectId(project_id))

        try:
            await test(email, send, revoke, list_pending)
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(CoreBase.metadata.drop_all, tables=TABLES)
            await engine.dispose()

    asyncio.run(main())


def test_an_invitation_is_inserted_read_back_and_emailed():
    async def test(email, send, revoke, list_pending):
        invitation = await send(email="new@x.io", role_id=EDITOR_ROLE, message="Join us")
        assert (invitation.email, invitation.role_id, invitation.message) == ("new@x.io", EDITOR_ROLE, "Join us")
        assert (invitation.invited_by_user_id, invitation.invited_by_name) == (ACTOR, "Actor")
        assert email.sent[0]["invite_url"].startswith("https://app.flowform.test/invitations/")
        assert await list_pending() == [invitation]

    run(test)


@pytest.mark.parametrize(
    "project_id,fields,error",
    [
        (1, {"email": "MEMBER@x.io"}, InviteeAlreadyMemberError),
        (1, {"email": "new@x.io", "role_id": OWNER_ROLE}, OwnerRoleNotAssignableError),
        (1, {"email": "new@x.io", "role_id": OTHER_PROJECT_ROLE}, ProjectRoleNotFoundError),
        (99, {"email": "new@x.io"}, ProjectNotFoundError),
    ],
    ids=["member, any case", "owner role", "another project's role", "missing project"],
)
def test_a_refused_send_inserts_nothing(project_id, fields, error):
    async def test(email, send, revoke, list_pending):
        with pytest.raises(error):
            await send(project_id, **fields)
        assert await list_pending() == []
        assert email.sent == []

    run(test)


def test_an_address_has_one_pending_invitation_even_under_concurrent_sends():
    async def test(email, send, revoke, list_pending):
        results = await asyncio.gather(*(send(email=address) for address in ("race@x.io", "Race@x.io", "RACE@x.io")), return_exceptions=True)
        assert sorted(type(result).__name__ for result in results) == sorted(
            [InvitationAlreadyPendingError.__name__] * 2 + [InvitationResponse.__name__]
        )
        assert len(await list_pending()) == 1

    run(test)


def test_an_invitation_that_cannot_be_emailed_is_not_kept():
    async def test(email, send, revoke, list_pending):
        email.fail = True
        with pytest.raises(EmailSendError):
            await send(email="new@x.io")
        email.fail = False
        assert isinstance(await send(email="new@x.io"), InvitationResponse)

    run(test)


def test_only_a_pending_invitation_of_the_project_is_revoked_and_the_address_can_be_invited_again():
    async def test(email, send, revoke, list_pending):
        invitation = await send(email="new@x.io")
        with pytest.raises(InvitationNotFoundError):
            await revoke(2, invitation.id)
        await revoke(1, invitation.id)
        with pytest.raises(InvitationNotRevocableError):
            await revoke(1, invitation.id)
        with pytest.raises(InvitationNotFoundError):
            await revoke(1, 999)
        assert await list_pending() == []
        assert (await send(email="new@x.io")).id != invitation.id

    run(test)
