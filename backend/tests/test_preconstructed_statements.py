"""Repository statements are built once, at import, and executed with each
call's values as parameters (docs/project-knowledge/backend/implementation/repository-statements.md)."""

import asyncio
import importlib
import inspect
import os
import re
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from asyncpg import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.api.guards.permissions import repository as permissions
from app.capabilities.survey_access.tokens import SurveyAccessGrant
from app.database.native import NativeDatabase, _Connection
from app.features.respondent.repositories import sessions
from app.features.respondent.services.snapshots import SnapshotService
from app.features.submissions import repository as submissions
from app.models.orm import ResponseBase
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
from tests.native_db import native_connection
from tests.settings_values import make_settings
from tests.test_respondents_postgres import database as database
from tests.test_submission_snapshots import request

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


def statements(name):
    module = importlib.import_module(name)
    for function in vars(module).values():
        if inspect.iscoroutinefunction(function) and function.__module__ == name:
            for symbol in function.__code__.co_names:
                sql = vars(module).get(symbol)
                if isinstance(sql, str) and sql.lstrip().startswith(("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "WITH ")):
                    yield sql


@pytest.mark.parametrize("name", MODULES)
def test_repository_uses_native_statements(name):
    assert "sqlalchemy" not in inspect.getsource(importlib.import_module(name)).lower()
    queries = list(statements(name))
    assert queries
    for query in queries:
        assert not re.search(r"\bFOR\s+(?:NO\s+KEY\s+UPDATE|UPDATE|(?:KEY\s+)?SHARE)\b|pg_.*advisory.*lock|LOCK\s+TABLE", query, re.I)


@pytest.mark.skipif(not os.environ.get("FLOWFORM_TEST_POSTGRES_URL"), reason="FLOWFORM_TEST_POSTGRES_URL is not set")
def test_postgres_prepares_repository_statements(database, response_database):
    async def prepare():
        async with native_connection() as conn:
            for name in MODULES:
                for sql in set(statements(name)):
                    await conn.prepare(sql)

    asyncio.run(prepare())


class Recorder:
    """A session that records each statement and its parameters, yielding between
    calls so concurrent repository calls interleave."""

    def __init__(self):
        self.calls = []

    async def fetchval(self, statement, *args):
        await asyncio.sleep(0)
        self.calls.append((statement, args))
        return "code"

    async def fetch(self, statement, *args):
        await asyncio.sleep(0)
        self.calls.append((statement, args))
        return []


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


def started() -> sessions.NewSession:
    now = datetime.now(UTC)
    return sessions.NewSession(
        SubmissionSessionId(uuid4()), "response", "a" * 64, now, now + timedelta(minutes=5), ProtocolVersion(1), b"public", b"private", b"locator"
    )


def test_concurrent_calls_share_each_statement_and_keep_their_own_values():
    recorder = Recorder()
    session = cast(Connection, recorder)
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
    batches = [([], None), ([SubmissionSessionId(uuid4())], SubmissionSessionId(uuid4())), (None, SubmissionSessionId(uuid4())), (None, None)]
    export_statements = (submissions._EXPORT_SELECTED, submissions._EXPORT_SELECTED_AFTER, submissions._EXPORT_AFTER, submissions._EXPORT_ALL)
    shared = [
        permissions.PROJECT_PERMISSIONS,
        permissions.SURVEY_PERMISSIONS,
        sessions._CREATE_SESSION,
        *export_statements,
    ]

    async def run():
        for _ in range(2):  # repeated: the second round reuses what the first used
            await asyncio.gather(
                *(
                    permissions.get_grant(cast(Connection, recorder), user, ProjectId(index), SurveyId(index) if index % 2 else None)
                    for index, user in enumerate(users)
                ),
                *(sessions.create_session(cast(Connection, recorder), access, started()) for access in accesses),
                *(submissions.export_batch(session, ProjectId(1), SurveyId(index), ids, after) for index, (ids, after) in enumerate(batches)),
            )

    asyncio.run(run())

    assert len(recorder.calls) == 2 * (len(users) + len(accesses) + len(batches))
    assert all(statement in shared for statement, _ in recorder.calls)
    # Every call passed its own parameters, holding its own values.
    assert len({id(parameters) for _, parameters in recorder.calls}) == len(recorder.calls)
    grants = [
        (statement, parameters)
        for statement, parameters in recorder.calls
        if statement in (permissions.PROJECT_PERMISSIONS, permissions.SURVEY_PERMISSIONS)
    ]
    for statement, parameters in grants:
        index = parameters[1]
        assert parameters == ((users[index], index, index) if index % 2 else (users[index], index))
        assert statement is (permissions.SURVEY_PERMISSIONS if index % 2 else permissions.PROJECT_PERMISSIONS)
    starts = [parameters for statement, parameters in recorder.calls if statement is sessions._CREATE_SESSION]
    assert len(starts) == 2 * len(accesses)
    for parameters in starts:
        access = accesses[parameters[0] - 10]
        assert parameters[4:7] == (access.link_id, access.assigned_subject_id, access.user_id)
    assert len({params[7] for params in starts}) == len(starts)
    exports = [(statement, parameters) for statement, parameters in recorder.calls if statement in export_statements]
    assert len(exports) == 2 * len(batches)
    for statement, parameters in exports:
        index = parameters[1]
        assert statement is export_statements[index]
        assert parameters[2:] == tuple(value for value in batches[index] if value is not None)


URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")


@pytest.fixture
def response_database():
    engine = create_async_engine(str(URL), poolclass=NullPool)

    async def reset():
        async with engine.begin() as connection:
            await connection.run_sync(ResponseBase.metadata.drop_all)
            await connection.run_sync(ResponseBase.metadata.create_all)

    asyncio.run(reset())
    yield native_connection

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
        # Each concurrent task owns its connection.
        async with response_database() as session, session.transaction():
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

        async with response_database() as session, session.transaction():
            await responses.erase_response(session, locators[1], protocol)
            await responses.delete_response(session, locators[2])
        assert await save(locators[1], MAX_REVISION - 1) is None
        assert (await read(locators[1]))[0] == (1, MAX_REVISION)
        assert await read(locators[2]) == (None, None)

    asyncio.run(run())


@pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")
def test_snapshot_uses_one_statement_and_preserves_normal_reset(response_database, credential, monkeypatch):
    statements = []
    execute = _Connection.execute

    async def capture(self, sql, *args, **kwargs):
        statements.append(sql)
        return await execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(_Connection, "execute", capture)

    async def scenario():
        database = NativeDatabase(make_settings(str(URL), str(URL)).database.response)
        async with database.resources():
            service = SnapshotService(credential.verifier, database)
            await service.save(request(credential.token))
            assert not statements, "save should not send BEGIN, COMMIT or reset SQL"
            async with response_database() as other:
                assert await responses.revision(other, ResponseLocator(b"L" * 32)) == (1, 1)
            async with database.acquire() as conn:
                await conn.execute("SET application_name = 'normal'")
            assert "RESET ALL" in statements[-1]
            with pytest.raises(RuntimeError, match="failed"):
                async with database.acquire(stateless=True) as conn:
                    await conn.execute("SET application_name = 'failed'")
                    raise RuntimeError("failed")
            assert "RESET ALL" in statements[-1]
            async with database.acquire() as conn:
                assert await conn.fetchval("SHOW application_name") not in {"normal", "failed"}

    asyncio.run(scenario())
