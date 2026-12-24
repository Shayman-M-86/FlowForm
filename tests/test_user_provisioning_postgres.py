"""The provisioning upsert against real PostgreSQL (ON CONFLICT, gen_random_uuid()).

Skipped unless FLOWFORM_TEST_POSTGRES_URL names a disposable database, e.g.
postgresql+asyncpg://postgres:postgres@localhost:5432/flowform_test. The test
creates and drops the users table there.
"""

import asyncio
import os
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.features.account.schemas import ProvisionUserRequest
from app.features.account.services import account as service
from app.models.orm import CoreBase, User
from tests.native_db import native_connection

URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")


def test_provisioning_creates_once_and_returns_the_same_user():
    assert URL is not None
    users = CoreBase.metadata.tables["users"]
    request = ProvisionUserRequest(auth0_user_id="auth0|pg", email="pg@x.io", email_verified=True)

    async def main():
        engine = create_async_engine(URL)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all, tables=[users])
            await connection.run_sync(CoreBase.metadata.create_all, tables=[users])

        async def provision():
            async with native_connection() as session:
                return await service.provision_user(session, request)

        try:
            # Concurrent first sign-ins race on the same Auth0 ID.
            results = await asyncio.gather(*(provision() for _ in range(5)))
            again = await provision()
            async with sessions() as session:
                rows = await session.scalar(select(func.count()).select_from(User))
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(CoreBase.metadata.drop_all, tables=[users])
            await engine.dispose()

        assert {result.user_id for result in results} == {again.user_id}
        assert isinstance(again.user_id, UUID)
        assert rows == 1

    asyncio.run(main())
