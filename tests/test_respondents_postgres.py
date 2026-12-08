"""Lock-free respondent writes racing each other on real PostgreSQL.

Skipped unless FLOWFORM_TEST_POSTGRES_URL names a disposable database, e.g.
postgresql+asyncpg://postgres:postgres@localhost:5432/flowform_test. The tests
create and drop the core tables there.

Each race starts the first write and leaves its transaction open. It then starts
the second write, which waits on the first one's row, and commits the first. No
read takes a lock, so the second write's outcome is decided by the schema and
the write itself.
"""

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.capabilities.respondents import repository
from app.capabilities.respondents.errors import SubjectChangedError
from app.features.submission_sessions import repository as sessions
from app.models.orm import CoreBase, SurveyKeyVersion
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyKeyVersionId, SurveyLinkId, UserId

URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")

PROJECT, SURVEY = ProjectId(1), SurveyId(2)
ANN, BEN = UserId(uuid4()), UserId(uuid4())


@pytest.fixture
def database():
    engine = create_async_engine(str(URL), poolclass=NullPool)

    async def setup():
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all)
            await connection.run_sync(CoreBase.metadata.create_all)
            await connection.execute(
                text(
                    "insert into users (id, auth0_user_id, email, email_verified) values (:ann, 'a|ann', 'ann@x.io', true), (:ben, 'a|ben', 'ben@x.io', true)"
                ),
                {"ann": ANN, "ben": BEN},
            )
            await connection.execute(text("insert into projects (id, name, slug) overriding system value values (1, 'Study', 'study')"))
            await connection.execute(
                text("insert into surveys (id, project_id, title, visibility) overriding system value values (2, 1, 'S', 'private')")
            )

    async def teardown():
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all)
        await engine.dispose()

    asyncio.run(setup())
    yield async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(teardown())


async def subject(sessions_: async_sessionmaker[AsyncSession], user: UserId | None = None) -> SubjectId:
    async with sessions_() as session, session.begin():
        return (await repository.create_subject(session, PROJECT, user, uuid4().hex[:12])).id


async def race(sessions_, first, second):
    """Run first with its transaction left open, start second, commit first, then return second's result or error."""
    async with sessions_() as a, sessions_() as b:
        await a.begin()
        await b.begin()
        await first(a)
        pending = asyncio.create_task(second(b))
        await asyncio.sleep(0.2)
        waited = not pending.done()
        await a.commit()
        try:
            return waited, await pending
        except Exception as error:  # noqa: BLE001 - the race's outcome is the assertion
            return waited, error
        finally:
            await b.rollback()


def test_merges_in_opposite_directions_cannot_form_a_cycle(database):
    async def scenario():
        x, y = await subject(database), await subject(database)
        return await race(
            database,
            lambda s: repository.merge_subject(s, PROJECT, x, y),
            lambda s: repository.merge_subject(s, PROJECT, y, x),
        )

    waited, outcome = asyncio.run(scenario())
    assert waited and isinstance(outcome, SubjectChangedError)


def test_a_subject_merged_away_while_gaining_an_alias_is_refused(database):
    async def scenario():
        source, middle, target = await subject(database), await subject(database), await subject(database)
        return await race(
            database,
            lambda s: repository.merge_subject(s, PROJECT, source, middle),
            lambda s: repository.merge_subject(s, PROJECT, middle, target),
        )

    waited, outcome = asyncio.run(scenario())
    assert waited and isinstance(outcome, SubjectChangedError)


def test_an_anonymous_merge_never_drops_an_account_bound_meanwhile(database):
    async def scenario():
        source, target = await subject(database), await subject(database)
        result = await race(
            database,
            lambda s: repository.attach_account(s, ANN, source),
            lambda s: repository.merge_subject(s, PROJECT, source, target),
        )
        async with database() as session:
            owner = await repository.get_user_subject(session, ANN, PROJECT)
        return result, owner, source

    (waited, outcome), owner, source = asyncio.run(scenario())
    assert waited and isinstance(outcome, SubjectChangedError)
    assert owner is not None and owner.id == source and owner.canonical_subject_id is None


def test_a_second_account_does_not_overwrite_the_first_binding(database):
    async def scenario():
        shared = await subject(database)
        result = await race(
            database,
            lambda s: repository.attach_account(s, ANN, shared),
            lambda s: repository.attach_account(s, BEN, shared),
        )
        async with database() as session:
            return result, await repository.get_user_subject(session, ANN, PROJECT), shared

    (waited, outcome), owner, shared = asyncio.run(scenario())
    assert waited and isinstance(outcome, SubjectChangedError)
    assert owner is not None and owner.id == shared


def test_one_account_gets_one_subject_when_created_twice_at_once(database):
    async def scenario():
        return await race(
            database,
            lambda s: repository.create_subject(s, PROJECT, ANN, "first"),
            lambda s: repository.create_subject(s, PROJECT, ANN, "second"),
        )

    waited, outcome = asyncio.run(scenario())
    assert waited and isinstance(outcome, SubjectChangedError)


def test_an_assigned_link_is_claimed_once(database):
    async def scenario():
        async with database() as session, session.begin():
            link = SurveyLinkId(
                (
                    await session.execute(
                        text(
                            "insert into survey_links (project_id, survey_id, name, token, assignment_source)"
                            " values (1, 2, 'n', 'token', 'manual') returning id"
                        )
                    )
                ).scalar_one()
            )
        return link, await race(database, lambda s: sessions.consume_link(s, link), lambda s: sessions.consume_link(s, link))

    link, (waited, second) = asyncio.run(scenario())
    assert waited and second is None


def test_only_one_first_key_is_inserted_and_the_other_start_reads_it(database):
    def key(version: int) -> SurveyKeyVersion:
        return SurveyKeyVersion(
            survey_id=SURVEY,
            version=SurveyKeyVersionId(version),
            protocol_version=1,  # type: ignore[arg-type]
            public_key=b"k",
            wrapped_private_key=b"k",
            wrapped_linkage_key=b"k",
            encryption_kms_key_arn="arn",
            linkage_kms_key_arn="arn",
        )

    async def second(session):
        inserted, active = await sessions.insert_key(session, key(2)), await sessions.active_key(session, SURVEY)
        return inserted, active.version if active is not None else None

    async def scenario():
        return await race(database, lambda s: sessions.insert_key(s, key(1)), second)

    waited, outcome = asyncio.run(scenario())
    assert not isinstance(outcome, Exception)
    inserted, active = outcome
    assert waited and inserted is None and active == 1
