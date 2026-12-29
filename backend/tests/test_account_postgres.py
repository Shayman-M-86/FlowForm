"""Account workflows against real PostgreSQL, with Auth0 faked.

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

from app.features.account.errors import AccountNotFoundError, AccountOwnsProjectsError
from app.features.account.schemas import ChangeEmailRequest, UpdateProfileRequest
from app.features.account.services.account import AccountService
from app.integrations.auth0.errors import IdentityConflictError
from app.integrations.auth0.management import Auth0Management, IdentityEmail
from app.models.orm import CoreBase
from app.models.schema.types import UserId
from tests.native_db import native_connection

URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")

TABLES = [CoreBase.metadata.tables[name] for name in ("users", "projects", "project_roles", "project_memberships", "project_invitations")]
OWNER, ANN = UserId(uuid4()), UserId(uuid4())

SEED = [
    (
        "insert into users (id, auth0_user_id, email, display_name, email_verified) values"
        " (:owner, 'auth0|owner', 'owner@x.io', 'Olive', true), (:ann, 'auth0|ann', 'ann@x.io', 'Ann', false)"
    ),
    "insert into projects (id, name, slug, created_by_user_id) overriding system value values (1, 'Study', 'study', :owner)",
    "insert into project_roles (id, project_id, name, is_system_role) overriding system value values (10, 1, 'Owner', true), (11, 1, 'Editor', false)",
    "insert into project_memberships (user_id, project_id, role_id) values (:owner, 1, 10), (:ann, 1, 11)",
    "insert into project_invitations (project_id, invited_email, invited_by_user_id, token_hash) values (1, 'new@x.io', :ann, 'h')",
]


class Auth0:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.identity = IdentityEmail("ann@x.io", verified=False)
        self.fail: Exception | None = None

    def __getattr__(self, name):
        async def call(*args, **kwargs):
            self.calls.append((name, *args))
            if self.fail:
                raise self.fail
            return self.identity if name == "get_email" else None

        return call


def run(test):
    """Run ``test(account, auth0, sql)`` on freshly seeded tables: ``account(method, *args)``
    calls an ``AccountService`` method in its own session; ``sql(query)`` runs one
    statement in its own transaction and returns one value."""

    async def main():
        assert URL is not None
        engine = create_async_engine(URL)
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all, tables=TABLES)
            await connection.run_sync(CoreBase.metadata.create_all, tables=TABLES)
            for statement in SEED:
                await connection.execute(text(statement), {"owner": OWNER, "ann": ANN})
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        auth0 = Auth0()
        service = AccountService(cast(Auth0Management, auth0))

        async def account(method: str, *args):
            async with native_connection() as session:
                return await getattr(service, method)(session, *args)

        async def sql(query: str, **parameters):
            async with sessions() as session, session.begin():
                return await session.scalar(text(query), parameters)

        try:
            await test(account, auth0, sql)
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(CoreBase.metadata.drop_all, tables=TABLES)
            await engine.dispose()

    asyncio.run(main())


def test_the_profile_is_read_and_the_display_name_kept_in_both_places():
    async def test(account, auth0, sql):
        assert (await account("get_profile", ANN)).display_name == "Ann"
        updated = await account("update_profile", ANN, UpdateProfileRequest(display_name="Ann B", nickname="annie"))
        assert updated.display_name == "Ann B"
        assert await sql("select display_name from users where id = :ann", ann=ANN) == "Ann B"
        assert auth0.calls == [("update_profile", "auth0|ann")]

    run(test)


def test_an_email_change_resets_verification_and_an_auth0_refusal_rolls_it_back():
    async def test(account, auth0, sql):
        await sql("update users set email_verified = true where id = :ann returning true", ann=ANN)
        auth0.fail = IdentityConflictError()
        with pytest.raises(IdentityConflictError):
            await account("change_email", ANN, ChangeEmailRequest(email="taken@x.io"))
        assert await sql("select email || ' ' || email_verified from users where id = :ann", ann=ANN) == "ann@x.io true"
        auth0.fail = None
        await account("change_email", ANN, ChangeEmailRequest(email="New@X.io"))
        assert await sql("select email || ' ' || email_verified from users where id = :ann", ann=ANN) == "new@x.io false"

    run(test)


def test_verification_can_be_retried_immediately():
    async def test(account, auth0, sql):
        assert (await account("check_verification", ANN)).email_verified is False
        auth0.identity = IdentityEmail("ANN@x.io", verified=True)
        assert (await account("check_verification", ANN)).email_verified is True
        assert [call[0] for call in auth0.calls] == ["get_email", "get_email"]
        assert await sql("select email_verified from users where id = :ann", ann=ANN) is True

    run(test)


def test_a_verified_answer_is_recorded():
    async def test(account, auth0, sql):
        auth0.identity = IdentityEmail("ANN@x.io", verified=True)
        assert (await account("check_verification", ANN)).email_verified is True
        assert await sql("select email_verified from users where id = :ann", ann=ANN) is True
        assert (await account("check_verification", ANN)).email_verified is True
        assert [call[0] for call in auth0.calls] == ["get_email"]

    run(test)


def test_a_project_owner_cannot_delete_their_account():
    async def test(account, auth0, sql):
        with pytest.raises(AccountOwnsProjectsError):
            await account("delete_account", OWNER)
        assert auth0.calls == []
        assert await sql("select count(*) from users where id = :owner", owner=OWNER) == 1

    run(test)


def test_deleting_an_account_removes_memberships_and_clears_references():
    async def test(account, auth0, sql):
        await account("delete_account", ANN)
        assert auth0.calls == [("delete_user", "auth0|ann")]
        assert await sql("select count(*) from users where id = :ann", ann=ANN) == 0
        assert await sql("select count(*) from project_memberships where user_id = :ann", ann=ANN) == 0
        assert await sql("select count(*) from project_invitations where invited_by_user_id is null") == 1
        with pytest.raises(AccountNotFoundError):
            await account("get_profile", ANN)

    run(test)
