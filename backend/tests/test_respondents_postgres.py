"""Disposable PostgreSQL coverage for subject creation and link completion."""

import asyncio
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.survey_access.tokens import SurveyAccess
from app.features.respondent.errors import (
    AccountAssociationRequiredError,
    LinkAccountMismatchError,
    LinkAlreadyUsedError,
    LinkNotFoundError,
    SurveyNoResponseStoreError,
)
from app.features.respondent.repositories import resolution
from app.features.respondent.repositories.sessions import get_completion, mark_completed
from app.features.respondent.schemas import StartSessionRequest
from app.features.respondent.services.resolution import RespondentLinkService, list_public_surveys
from app.features.respondent.services.sessions import SessionService
from app.features.surveys.errors import LinkInUseError
from app.features.surveys.repositories import links, publishing
from app.features.surveys.schemas import CreateLinkRequest
from app.helpers import token_hash
from app.models.orm import CoreBase, ProjectSubject, ResponseStore, SubmissionSession, Survey, SurveyLink, SurveyVersion
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, SurveyId, SurveyKeyVersionId, UserId
from tests.native_db import native_connection
from tests.test_submission_sessions import MemoryKMS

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
                text("insert into surveys (id, project_id, title, visibility) overriding system value values (2, 1, 'S', 'link_only')")
            )

    async def teardown():
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all)
        await engine.dispose()

    asyncio.run(setup())
    yield async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(teardown())


@pytest.fixture
def workflow(database, credential, survey_key_cache):
    keys = SurveyKeys(MemoryKMS(), "test", "encryption", "linkage")
    access = SurveyAccess(SecretStr("s" * 32))

    async def setup():
        key = await keys.create(SURVEY, SurveyKeyVersionId(1))
        async with native_connection() as conn:
            await publishing.insert_key(conn, key)
        async with database() as session, session.begin():
            store = await session.scalar(
                insert(ResponseStore)
                .values(project_id=PROJECT, name="Responses", store_type="platform", connection_reference={"bind_key": "response"})
                .returning(ResponseStore.id)
            )
            version = await session.scalar(
                insert(SurveyVersion)
                .values(
                    survey_id=SURVEY,
                    version_number=1,
                    status="published",
                    answer_definitions=credential.claim,
                    content=SurveyContent(title="Study", sections=[]),
                )
                .returning(SurveyVersion.id)
            )
            await session.execute(
                update(Survey)
                .where(Survey.id == SURVEY)
                .values(visibility="general", public_slug="study", published_version_id=version, default_response_store_id=store)
            )
        return key, store, version

    key, store, version = asyncio.run(setup())
    return SimpleNamespace(
        db=database,
        cache=survey_key_cache,
        access=access,
        keys=keys,
        key=key,
        store=store,
        version=version,
        resolver=RespondentLinkService(access),
        starter=SessionService(access, credential.issuer, ResponseRecovery(keys, "response")),
    )


async def resolve(workflow, user=None, link=None):
    async with native_connection() as session:
        if link is None:
            return await workflow.resolver.resolve_public(session, workflow.cache, "study")
        code = await links.get_code(session, PROJECT, SURVEY, link.id)
        assert code is not None
        return await workflow.resolver.resolve_link(session, user, workflow.cache, code)


async def start(workflow, resolved, user=None):
    async with native_connection() as conn:
        return await workflow.starter.start(conn, user, workflow.cache, StartSessionRequest(access_token=resolved.access.token))


def test_general_starts_create_independent_anonymous_subjects(workflow):
    async def scenario():
        resolved = await resolve(workflow)
        first, second = await asyncio.gather(start(workflow, resolved), start(workflow, resolved))
        assert first.subject_code != second.subject_code
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(ProjectSubject)) == 2
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 2

    asyncio.run(scenario())


def test_authenticated_general_starts_reuse_the_account_subject(workflow):
    async def scenario():
        async with workflow.db() as session, session.begin():
            link = SurveyLink(project_id=PROJECT, survey_id=SURVEY, name="Account", assignment_source="manual", require_authentication=True)
            session.add(link)
            await session.flush()
        resolved = await resolve(workflow, ANN, link)
        first, second = await asyncio.gather(start(workflow, resolved, ANN), start(workflow, resolved, ANN))
        assert first.subject_code == second.subject_code
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(ProjectSubject)) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("assigned", [False, True])
def test_completion_claims_are_atomic_across_independent_attempts(workflow, assigned):
    async def scenario():
        async with workflow.db() as session, session.begin():
            subject = ProjectSubject(project_id=PROJECT, subject_code="assigned")
            session.add(subject)
            await session.flush()
            link = SurveyLink(
                project_id=PROJECT, survey_id=SURVEY, name="Entry", assignment_source="manual", assigned_subject_id=subject.id if assigned else None
            )
            session.add(link)
            await session.flush()
        resolved = await resolve(workflow, link=link)
        await asyncio.gather(start(workflow, resolved), start(workflow, resolved))
        async with workflow.db() as session:
            records = list(await session.scalars(select(SubmissionSession).where(SubmissionSession.link_id == link.id)))
            current = await session.get(SurveyLink, link.id)
            assert current.completion_count == 0

        async def finish(record):
            try:
                async with native_connection() as conn, conn.transaction():
                    completion = await get_completion(conn, record.completion_token_hash)
                    assert completion is not None and completion.id == record.id
                    await workflow.starter.recovery.locator(completion, completion.linkage_key)
                    await mark_completed(conn, completion, 1, datetime.now(UTC))
                return True
            except LinkAlreadyUsedError:
                return False

        results = await asyncio.gather(*(finish(record) for record in records))
        assert sum(results) == (1 if assigned else 2)
        async with workflow.db() as session:
            current = await session.get(SurveyLink, link.id)
            assert current.completion_count == sum(results)
            count = await session.scalar(select(func.count()).select_from(SubmissionSession).where(SubmissionSession.session_status == "completed"))
            assert count == sum(results)
        if assigned:
            with pytest.raises(LinkAlreadyUsedError):
                await resolve(workflow, link=link)
            assert (await start(workflow, resolved)).subject_code == "assigned"

    asyncio.run(scenario())


def test_verified_grant_survives_revocation_and_pins_the_original_subject(workflow):
    async def scenario():
        async with workflow.db() as session, session.begin():
            subject = ProjectSubject(project_id=PROJECT, subject_code="original", user_id=ANN)
            session.add(subject)
            await session.flush()
            link = SurveyLink(
                project_id=PROJECT,
                survey_id=SURVEY,
                name="Entry",
                assignment_source="manual",
                assigned_subject_id=subject.id,
                require_authentication=True,
            )
            session.add(link)
            await session.flush()
        resolved = await resolve(workflow, ANN, link)
        async with native_connection() as conn, conn.transaction():
            await conn.execute("UPDATE survey_links SET is_active = false WHERE id = $1", link.id)
            await conn.execute("UPDATE project_subjects SET user_id = $1 WHERE id = $2", BEN, subject.id)
            await conn.execute("UPDATE response_stores SET is_active = false WHERE id = $1", workflow.store)
        workflow.cache.delete(SURVEY, workflow.key.version)
        assert (await start(workflow, resolved, ANN)).subject_code == "original"

    asyncio.run(scenario())


def test_resolution_requires_an_active_platform_store(workflow):
    async def scenario():
        async with native_connection() as conn:
            await conn.execute("UPDATE response_stores SET is_active = false WHERE id = $1", workflow.store)
            with pytest.raises(SurveyNoResponseStoreError):
                await resolve(workflow)
            await conn.execute("UPDATE response_stores SET is_active = true, connection_reference = '{}'::jsonb WHERE id = $1", workflow.store)
            with pytest.raises(SurveyNoResponseStoreError):
                await resolve(workflow)

    asyncio.run(scenario())


def test_restoring_authentication_settings_does_not_reactivate_old_urls(workflow):
    async def scenario():
        async with native_connection() as conn:
            link = await links.insert_link(conn, PROJECT, SURVEY, CreateLinkRequest(name="Study"))
            code = await links.get_code(conn, PROJECT, SURVEY, link.id)
            assert code is not None
            await workflow.resolver.resolve_link(conn, None, workflow.cache, code)
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"require_authentication": True})
            with pytest.raises(LinkNotFoundError):
                await workflow.resolver.resolve_link(conn, ANN, workflow.cache, code)
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"require_authentication": False})
            with pytest.raises(LinkNotFoundError):
                await workflow.resolver.resolve_link(conn, None, workflow.cache, code)

    asyncio.run(scenario())


def test_resolution_and_explicit_association(workflow):
    async def scenario():
        async with workflow.db() as session, session.begin():
            subject = ProjectSubject(project_id=PROJECT, subject_code="invitee", contact_email="ANN@x.io")
            session.add(subject)
            await session.flush()
            link = SurveyLink(
                project_id=PROJECT,
                survey_id=SURVEY,
                name="Entry",
                assignment_source="manual",
                assigned_subject_id=subject.id,
                require_authentication=True,
            )
            session.add(link)
            await session.flush()
        with pytest.raises(AccountAssociationRequiredError):
            await resolve(workflow, ANN, link)
        async with native_connection() as conn:
            code = link.code
            observed = await resolution.association(conn, ANN, code)
            assert observed is not None
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"is_active": False})
            assert not await resolution.associate_account(conn, ANN, code, observed)
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"is_active": True})
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"require_authentication": False})
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"require_authentication": True})
            assert not await resolution.associate_account(conn, ANN, code, observed)
            with pytest.raises(LinkNotFoundError):
                await workflow.resolver.associate(conn, ANN, code)
            code = await links.get_code(conn, PROJECT, SURVEY, link.id)
            assert code is not None
            await workflow.resolver.associate(conn, ANN, code)
            await workflow.resolver.associate(conn, ANN, code)
            with pytest.raises(LinkAccountMismatchError):
                await workflow.resolver.associate(conn, BEN, code)
        result = await resolve(workflow, ANN, link)
        grant = workflow.access.verify(result.access.token)
        assert (grant.user_id, grant.assigned_subject_id) == (ANN, subject.id)

    asyncio.run(scenario())


def test_public_catalogue_paginates_only_general_surveys(workflow):
    async def scenario():
        async with native_connection() as conn:
            await conn.execute("INSERT INTO surveys (project_id, title, visibility) VALUES ($1, 'Hidden', 'link_only')", PROJECT)
            first = await list_public_surveys(conn, 1, 1)
            second = await list_public_surveys(conn, 2, 1)
            assert first.total == second.total == 1
            assert [survey.public_slug for survey in first.items] == ["study"]
            assert second.items == []

    asyncio.run(scenario())


def test_concurrent_replays_count_one_completion(workflow):
    async def scenario():
        async with native_connection() as conn:
            link = await links.insert_link(conn, PROJECT, SURVEY, CreateLinkRequest(name="Reusable"))
            started = await start(workflow, await resolve(workflow, link=link))
            with pytest.raises(LinkInUseError):
                await links.update_link(conn, PROJECT, SURVEY, link.id, {"assigned_subject_id": uuid4()})
            digest = token_hash(started.completion_token)
            record = await get_completion(conn, digest)
            assert record is not None

            async def complete():
                async with native_connection() as other:
                    return await mark_completed(other, record, 1, datetime.now(UTC))

            assert sum(await asyncio.gather(complete(), complete())) == 1
            assert await conn.fetchval("SELECT completion_count FROM survey_links WHERE id = $1", link.id) == 1

    asyncio.run(scenario())
