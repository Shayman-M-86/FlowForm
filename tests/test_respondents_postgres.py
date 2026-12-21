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
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro
from app.features.respondent.errors import LinkAlreadyUsedError
from app.features.respondent.repositories.sessions import mark_completed
from app.features.respondent.schemas import StartSessionRequest
from app.features.respondent.services.resolution import RespondentLinkService
from app.features.respondent.services.sessions import SessionService
from app.features.surveys.services.links import link_url
from app.models.orm import CoreBase, ProjectSubject, ResponseStore, SubmissionSession, Survey, SurveyLink, SurveyVersion
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, SurveyId, SurveyKeyVersionId, UserId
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
        async with database() as session, session.begin():
            session.add(key)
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
        resolver=RespondentLinkService(SurveyInvitations(SecretStr("s" * 32)), access),
        starter=SessionService(access, credential.issuer, ResponseRecovery(keys, "response")),
    )


async def resolve(workflow, user=None, link=None):
    async with workflow.db() as session:
        if link is None:
            return await workflow.resolver.resolve_public(session, workflow.cache, "study")
        token = (
            link_url(link, "https://example.test/respond", SurveyIntro("Study", None), workflow.resolver.invitations)
            .split("#invitation=", 1)[1]
            .split("&", 1)[0]
        )
        return await workflow.resolver.resolve_link(session, user, workflow.cache, token)


async def start(workflow, resolved, user=None):
    async with workflow.db() as session:
        return await workflow.starter.start(session, user, workflow.cache, StartSessionRequest(access_token=resolved.access.token))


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
                async with workflow.db() as session, session.begin():
                    await mark_completed(session, record, 1, datetime.now(UTC))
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

    asyncio.run(scenario())
