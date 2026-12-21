"""Repository statements are built once, at import, and executed with each
call's values as parameters (docs/architecture/repository-statements.md)."""

import asyncio
import importlib
import os
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import ClauseElement
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.guards.permissions import repository as permissions
from app.capabilities.survey_access.tokens import SurveyAccessGrant
from app.features.respondent.repositories import sessions
from app.features.submissions import repository as submissions
from app.models.orm import ResponseBase, SubmissionSession
from app.models.schema.limits import MAX_REVISION
from app.models.schema.types import (
    ProjectId,
    ProtocolVersion,
    ResponseLocator,
    ResponseStoreId,
    SnapshotRevision,
    SubjectId,
    SubmissionSessionId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    UserId,
)
from app.repositories import responses

MODULES = (
    "app.api.guards.permissions.repository",
    "app.features.account.repository",
    "app.features.projects.repositories.invitations",
    "app.features.projects.repositories.members",
    "app.features.projects.repositories.projects",
    "app.features.projects.repositories.roles",
    "app.features.respondent.repositories.resolution",
    "app.features.respondent.repositories.sessions",
    "app.features.subjects.repository",
    "app.features.submissions.repository",
    "app.features.surveys.repositories.links",
    "app.features.surveys.repositories.publishing",
    "app.features.surveys.repositories.surveys",
    "app.features.surveys.repositories.versions",
    "app.repositories.responses",
    "app.repositories.users",
    "app.workers.submission_cleanup",
)
DIALECT = postgresql.asyncpg.dialect()


def module_statements():
    """Each ``_NAME`` statement of the modules, and each shape of a ``_NAME`` dict of shapes."""
    for name in MODULES:
        for attribute, value in vars(importlib.import_module(name)).items():
            if not (attribute.startswith("_") and attribute.isupper()):
                continue
            shapes = value.items() if isinstance(value, dict) else [("", value)]
            for shape, statement in shapes:
                if isinstance(statement, ClauseElement):
                    yield pytest.param(statement, id=f"{name.rpartition('.')[2]}.{attribute}{shape}")


def parameter_names(statement) -> list[str]:
    """The named (non-anonymous) parameters a call passes."""
    return sorted(name for name, bind in statement.compile(dialect=DIALECT).binds.items() if not bind.unique)


@pytest.mark.parametrize("statement", list(module_statements()))
def test_each_statement_compiles_with_the_parameters_it_is_executed_with(statement):
    # Executing compiles with the parameter names as column keys. In an INSERT
    # or UPDATE, SQLAlchemy reserves its table's column names for the VALUES or
    # SET clause, and refuses another parameter with one of those names here.
    statement.compile(dialect=DIALECT, column_keys=parameter_names(statement))


class Recorder:
    """A session that records each statement and its parameters, yielding between
    calls so concurrent repository calls interleave."""

    def __init__(self):
        self.calls = []

    async def execute(self, statement, parameters=None):
        await asyncio.sleep(0)
        self.calls.append((statement, parameters))
        return SimpleNamespace(all=list, one=lambda: SimpleNamespace(available=True, code="code"))


def grant(link: SurveyLinkId | None, subject: SubjectId | None, user: UserId | None, project: int) -> SurveyAccessGrant:
    return SurveyAccessGrant(
        project_id=ProjectId(project),
        survey_id=SurveyId(project + 1),
        version_id=SurveyVersionId(project + 2),
        user_id=user,
        response_store_id=ResponseStoreId(project + 3),
        link_id=link,
        assigned_subject_id=subject,
        key_version=SurveyKeyVersionId(1),
        public_keys_digest="d",
        answer_definitions="a",
    )


def started(access: SurveyAccessGrant) -> SubmissionSession:
    record = SimpleNamespace(**{column.key: None for column in sessions.SESSION_COLUMNS})
    record.id, record.project_id, record.link_id = uuid4(), access.project_id, access.link_id
    return cast(SubmissionSession, record)


def test_concurrent_calls_share_each_statement_and_keep_their_own_values():
    recorder = Recorder()
    session = cast(AsyncSession, recorder)
    users = [UserId(uuid4()) for _ in range(4)]
    accesses = [
        grant(link, subject, user, project)
        for project, (link, subject, user) in enumerate(
            [
                (None, None, None),
                (None, None, UserId(uuid4())),
                (SurveyLinkId(uuid4()), None, None),
                (SurveyLinkId(uuid4()), None, UserId(uuid4())),
                (SurveyLinkId(uuid4()), SubjectId(uuid4()), None),
                (SurveyLinkId(uuid4()), SubjectId(uuid4()), UserId(uuid4())),
            ],
            start=10,
        )
    ]
    batches = [([], None), ([SubmissionSessionId(uuid4())], None), (None, SubmissionSessionId(uuid4())), (None, None)]
    shared = [
        permissions._GET_PROJECT_GRANT,
        permissions._GET_SURVEY_GRANT,
        *sessions._CREATE_SESSION.values(),
        *submissions._EXPORT_BATCH.values(),
    ]
    keys = [statement._generate_cache_key() for statement in shared]

    async def run():
        for _ in range(2):  # repeated: the second round reuses what the first used
            await asyncio.gather(
                *(permissions.get_grant(session, user, ProjectId(index), SurveyId(index) if index % 2 else None) for index, user in enumerate(users)),
                *(sessions.create_session(session, access, started(access)) for access in accesses),
                *(submissions.export_batch(session, ProjectId(1), SurveyId(index), ids, after) for index, (ids, after) in enumerate(batches)),
            )

    asyncio.run(run())

    assert len(recorder.calls) == 2 * (len(users) + len(accesses) + len(batches))
    assert all(statement in shared for statement, _ in recorder.calls)
    assert [statement._generate_cache_key() for statement in shared] == keys
    # Every call passed its own parameters, holding its own values.
    assert len({id(parameters) for _, parameters in recorder.calls}) == len(recorder.calls)
    grants = [(statement, parameters) for statement, parameters in recorder.calls if parameters.keys() == {"user_id", "project_id", "survey_id"}]
    for statement, parameters in grants:
        index = parameters["project_id"]
        assert parameters == {"user_id": users[index], "project_id": index, "survey_id": index if index % 2 else None}
        assert statement is (permissions._GET_SURVEY_GRANT if index % 2 else permissions._GET_PROJECT_GRANT)
    starts = [(statement, parameters) for statement, parameters in recorder.calls if "new_subject_id" in parameters]
    assert {statement for statement, _ in starts} == {
        sessions._CREATE_SESSION[access.link_id is not None, access.assigned_subject_id is not None, access.user_id is not None]
        for access in accesses
    }
    for statement, parameters in starts:
        access = accesses[parameters["project_id"] - 10]
        assert statement is sessions._CREATE_SESSION[access.link_id is not None, access.assigned_subject_id is not None, access.user_id is not None]
        assert (parameters["link_id"], parameters["user_id"], parameters["session_link_id"]) == (access.link_id, access.user_id, access.link_id)
    exports = [(statement, parameters) for statement, parameters in recorder.calls if "session_ids" in parameters]
    for statement, parameters in exports:
        ids, after = batches[parameters["survey_id"]]
        assert statement is submissions._EXPORT_BATCH[ids is not None, after is not None]
        assert (parameters["session_ids"], parameters["after"]) == (ids, after)


URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")


@pytest.fixture
def response_database():
    engine = create_async_engine(str(URL), poolclass=NullPool)

    async def reset():
        async with engine.begin() as connection:
            await connection.run_sync(ResponseBase.metadata.drop_all)
            await connection.run_sync(ResponseBase.metadata.create_all)

    asyncio.run(reset())
    yield async_sessionmaker(engine, expire_on_commit=False)

    async def teardown():
        async with engine.begin() as connection:
            await connection.run_sync(ResponseBase.metadata.drop_all)
        await engine.dispose()

    asyncio.run(teardown())


@pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")
def test_concurrent_response_writes_each_keep_their_own_values(response_database):
    locators = [ResponseLocator(bytes([index]) * 32) for index in range(12)]
    protocol = ProtocolVersion(1)

    async def save(locator: ResponseLocator, revision: int) -> int | None:
        # One session per task: concurrent tasks never share an AsyncSession.
        async with response_database() as session, session.begin():
            return await responses.save_snapshot(session, locator, protocol, SnapshotRevision(revision), locator + revision.to_bytes(8))

    async def read(locator: ResponseLocator):
        async with response_database() as session:
            return await responses.revision(session, locator), await responses.get_response(session, locator)

    async def run():
        # Each locator's revision is its index plus one: concurrent first saves.
        assert await asyncio.gather(*(save(locator, index + 1) for index, locator in enumerate(locators))) == [index + 1 for index in range(12)]
        # Repeated: newer saves write; an older or equal one does not.
        assert await asyncio.gather(*(save(locator, index + 5) for index, locator in enumerate(locators))) == [index + 5 for index in range(12)]
        assert await save(locators[0], 3) is None
        for index, locator in enumerate(locators):
            stored_revision, stored = await read(locator)
            assert stored_revision == (1, index + 5)
            assert stored is not None
            assert stored.encrypted_payload == locator + (index + 5).to_bytes(8)

        async with response_database() as session:
            assert await responses.get_responses(session, []) == {}
            assert await responses.get_response(session, ResponseLocator(b"\xff" * 32)) is None
            assert await responses.revision(session, ResponseLocator(b"\xff" * 32)) is None
            chosen = await responses.get_responses(session, set(locators[3:6]))
            assert set(chosen) == set(locators[3:6])

        async with response_database() as session, session.begin():
            await responses.erase_response(session, locators[1], protocol)
            await responses.delete_response(session, locators[2])
        assert await save(locators[1], MAX_REVISION - 1) is None
        assert (await read(locators[1]))[0] == (1, MAX_REVISION)
        assert await read(locators[2]) == (None, None)

    asyncio.run(run())
