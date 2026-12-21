"""Real PostgreSQL statement counts, atomic identity plans and concurrent starts.

Uses only the disposable database named by FLOWFORM_TEST_POSTGRES_URL.
"""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import msgspec
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import event, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.capabilities.encryption.material import generate_material
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.survey_access.tokens import BindSubject, CreateSubject, IdentityPlan, ReuseSubject, SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro
from app.database.integrity import violated_constraint
from app.features.projects.errors import ProjectHasSubmissionsError
from app.features.projects.repositories import projects
from app.features.respondent.errors import LinkAlreadyUsedError, SubjectChangedError, SurveyUnavailableError
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.repositories import sessions
from app.features.respondent.schemas import StartSessionRequest, identity_of
from app.features.respondent.services.resolution import RespondentLinkService
from app.features.respondent.services.sessions import SessionService
from app.features.surveys.errors import SurveyHasSubmissionsError
from app.features.surveys.repositories import publishing, surveys
from app.features.surveys.services.links import link_url
from app.models.orm import (
    CoreBase,
    ProjectSubject,
    ProjectSubjectToken,
    ResponseStore,
    SubmissionSession,
    Survey,
    SurveyKeyVersion,
    SurveyLink,
    SurveyVersion,
)
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, ProtocolVersion, SubjectId, SubmissionSessionId, SurveyId, SurveyKeyVersionId, UserId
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
                text("insert into surveys (id, project_id, title, visibility) overriding system value values (2, 1, 'S', 'private')")
            )

    async def teardown():
        async with engine.begin() as connection:
            await connection.run_sync(CoreBase.metadata.drop_all)
        await engine.dispose()

    asyncio.run(setup())
    yield async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(teardown())


async def create_subject(session, user=None, code=None):
    person = (
        await session.scalars(
            insert(ProjectSubject).values(project_id=PROJECT, user_id=user, subject_code=code or uuid4().hex[:12]).returning(ProjectSubject)
        )
    ).one()
    await session.execute(
        insert(ProjectSubjectToken).values(project_subject_id=person.id, token_hash=uuid4().hex, expires_at=datetime.now(UTC) + timedelta(days=1))
    )
    return person


async def invitation(session, assigned_id=None):
    return (
        await session.scalars(
            insert(SurveyLink)
            .values(
                project_id=PROJECT,
                survey_id=SURVEY,
                name="Invitation",
                token=uuid4().hex,
                assignment_source="manual",
                link_type="authenticated" if assigned_id else "general",
                assigned_subject_id=assigned_id,
            )
            .returning(SurveyLink)
        )
    ).one()


async def race(database, first, second):
    async with database() as a, database() as b:
        await a.begin()
        await b.begin()
        await first(a)
        pending = asyncio.create_task(second(b))
        await asyncio.sleep(0.1)
        waited = not pending.done()
        await a.commit()
        try:
            return waited, await asyncio.wait_for(pending, 10)
        except Exception as error:  # noqa: BLE001 - the raced outcome is the assertion
            return waited, error
        finally:
            await b.rollback()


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
                .values(visibility="public", public_slug="study", published_version_id=version, default_response_store_id=store)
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


async def resolve(workflow, user=None, recognition=None, link=None):
    async with workflow.db() as session:
        if link is None:
            return await workflow.resolver.resolve_public(session, user, workflow.cache, "study", recognition)
        token = (
            link_url(link, "https://example.test/respond", SurveyIntro("Study", None), workflow.resolver.invitations)
            .split("#invitation=", 1)[1]
            .split("&", 1)[0]
        )
        return await workflow.resolver.resolve_link(session, user, workflow.cache, token, recognition)


async def start(workflow, resolved, user=None):
    async with workflow.db() as session:
        return await workflow.starter.start(session, user, workflow.cache, StartSessionRequest(access_token=resolved.access.token))


def record(workflow, grant):
    session_id = SubmissionSessionId(uuid4())
    key = workflow.key
    material = generate_material("test", key.survey_id, key.version, session_id, (key.protocol_version, key.public_key, key.linkage_public_key))
    now = datetime.now(UTC)
    row = SubmissionSession(
        project_id=PROJECT,
        survey_id=SURVEY,
        survey_version_id=workflow.version,
        response_store_id=workflow.store,
        store_namespace="response",
        completion_token_hash=sha256(uuid4().bytes).hexdigest(),
        project_subject_id=grant.subject_id,
        link_id=grant.link_id,
        key_version=workflow.key.version,
        protocol_version=workflow.key.protocol_version,
        session_public_key=material.public_key,
        protected_private_key=material.protected_private_key,
        protected_response_locator=material.protected_locator,
        expires_at=now + timedelta(hours=1),
    )
    row.id, row.started_at = session_id, now
    return row


@pytest.mark.parametrize("kind", ["new", "new_account", "recognized", "bind_browser", "account", "assigned", "transfer", "alias"])
@pytest.mark.parametrize("miss", [False, True])
def test_resolution_is_one_read_and_start_is_one_write(workflow, kind, miss):
    async def scenario():
        user = ANN if kind in {"new_account", "bind_browser", "account", "transfer"} else None
        browser, link, person = None, None, None
        before_subjects = 0
        async with workflow.db() as session, session.begin():
            if kind not in {"new", "new_account"}:
                person = await create_subject(session, ANN if kind in {"account", "transfer"} else None)
                browser = "browser"
                await session.execute(
                    insert(ProjectSubjectToken).values(
                        project_subject_id=person.id,
                        token_hash=sha256(browser.encode()).hexdigest(),
                        expires_at=datetime.now(UTC) + timedelta(days=1),
                    )
                )
                if kind in {"assigned", "transfer", "alias"}:
                    target = await create_subject(session)
                    await session.execute(update(ProjectSubject).where(ProjectSubject.id == target.id).values(contact_email="ann@x.io"))
                    if kind == "alias":
                        await session.execute(update(ProjectSubject).where(ProjectSubject.id == person.id).values(canonical_subject_id=target.id))
                    link = await invitation(session, target.id)
                    if kind != "transfer":
                        link.link_type = "private"
                before_subjects = await session.scalar(select(func.count()).select_from(ProjectSubject))
        statements = []
        engine = workflow.db.kw["bind"]

        def capture(conn, cursor, statement, parameters, context, many):
            statements.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", capture)
        resolved = await resolve(workflow, user, browser, link)
        assert len(statements) == 1 and statements[0].startswith("SELECT")
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
        grant = workflow.access.verify(resolved.access.token)
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(ProjectSubject)) == before_subjects
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 0
            if kind == "transfer":
                assert person is not None
                assert (await session.get(ProjectSubject, person.id)).user_id == ANN
        if miss:
            workflow.cache.delete(grant.survey_id, grant.key_version)
        statements.clear()
        event.listen(engine.sync_engine, "before_cursor_execute", capture)
        response, cookie = await start(workflow, resolved, user)
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
        assert len(statements) == 1 + miss
        assert "INSERT INTO submission_sessions" in statements[-1]
        assert workflow.keys.kms.opens == []
        assert response.subject_code == grant.identity.subject_code and (cookie is not None) == (grant.identity.recognition is not None)
        async with workflow.db() as session:
            subject = await session.get(ProjectSubject, grant.subject_id)
            assert subject is not None
            assert subject.user_id == (user if kind in {"new_account", "bind_browser", "account", "transfer"} else None)
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 1
            if cookie:
                recognized = await session.scalar(
                    select(ProjectSubjectToken).where(ProjectSubjectToken.token_hash == sha256(cookie.encode()).hexdigest())
                )
                assert recognized is not None and recognized.project_subject_id == subject.id
            if link is not None:
                assert (await session.get(SurveyLink, link.id)).used_at is not None
            if kind == "transfer":
                assert person is not None
                previous = await session.get(ProjectSubject, person.id)
                assert previous.user_id is None and previous.canonical_subject_id == subject.id

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure", ["version_deleted", "store_disabled", "target_changed", "source_bound", "source_released", "link_reassigned", "bad_insert"]
)
def test_failed_start_rolls_back_every_identity_and_link_change(workflow, failure):
    async def scenario():
        async with workflow.db() as session, session.begin():
            source = await create_subject(session, ANN)
            target = await create_subject(session)
            await session.execute(update(ProjectSubject).where(ProjectSubject.id == target.id).values(contact_email="ann@x.io"))
            link = await invitation(session, target.id)
        resolved = await resolve(workflow, ANN, link=link)
        grant = workflow.access.verify(resolved.access.token)
        row = record(workflow, grant)
        async with workflow.db() as session, session.begin():
            if failure == "version_deleted":
                await session.execute(update(SurveyVersion).where(SurveyVersion.id == workflow.version).values(deleted_at=datetime.now(UTC)))
            if failure == "store_disabled":
                await session.execute(update(ResponseStore).values(is_active=False))
            if failure == "target_changed":
                await session.execute(update(ProjectSubject).where(ProjectSubject.id == target.id).values(user_id=BEN))
            if failure == "source_bound":
                await session.execute(update(ProjectSubject).where(ProjectSubject.id == source.id).values(user_id=BEN))
            if failure == "source_released":
                await session.execute(update(ProjectSubject).where(ProjectSubject.id == source.id).values(user_id=None))
            if failure == "link_reassigned":
                await session.execute(update(SurveyLink).where(SurveyLink.id == link.id).values(assigned_subject_id=source.id))
        if failure == "bad_insert":
            row.completion_token_hash = "invalid"
        with pytest.raises((SurveyUnavailableError, SubjectChangedError, LinkAlreadyUsedError, IntegrityError)):
            async with workflow.db() as session, session.begin():
                await sessions.create_session(session, grant, row, sha256(b"new-cookie").hexdigest())
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 0
            assert (await session.get(SurveyLink, link.id)).used_at is None
            assert (await session.get(ProjectSubject, source.id)).canonical_subject_id is None
            assert (
                await session.scalar(
                    select(func.count()).select_from(ProjectSubjectToken).where(ProjectSubjectToken.token_hash == sha256(b"new-cookie").hexdigest())
                )
                == 0
            )

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["single_use", "different_accounts", "opposite_merges", "new_account"])
def test_concurrent_atomic_starts_preserve_ownership_and_single_use(workflow, case):
    async def scenario():
        async with workflow.db() as session, session.begin():
            a, b = await create_subject(session), await create_subject(session)
            link = await invitation(session, a.id)
        resolved = await resolve(workflow)
        base = workflow.access.verify(resolved.access.token)
        reuse = ReuseSubject(user_id=None, expected_owner=None)
        first = msgspec.structs.replace(base, identity=IdentityPlan(subject_id=a.id, subject_code=a.subject_code, operation=reuse))
        if case == "single_use":
            first = msgspec.structs.replace(first, link_id=link.id, single_use=True, assigned_subject_id=a.id)
            second = first
        elif case == "different_accounts":
            first = msgspec.structs.replace(first, identity=msgspec.structs.replace(first.identity, operation=BindSubject(user_id=ANN)))
            second = msgspec.structs.replace(first, identity=msgspec.structs.replace(first.identity, operation=BindSubject(user_id=BEN)))
        elif case == "opposite_merges":
            first = msgspec.structs.replace(first, identity=msgspec.structs.replace(first.identity, anonymous_source=b.id))
            second = msgspec.structs.replace(
                first, identity=IdentityPlan(subject_id=b.id, subject_code=b.subject_code, operation=reuse, anonymous_source=a.id)
            )
        else:
            first = msgspec.structs.replace(base, identity=msgspec.structs.replace(base.identity, operation=CreateSubject(user_id=ANN)))
            second = msgspec.structs.replace(
                first, identity=msgspec.structs.replace(first.identity, subject_id=SubjectId(uuid4()), subject_code="other")
            )
        waited, outcome = await race(
            workflow.db,
            lambda s: sessions.create_session(s, first, record(workflow, first), sha256(b"first-cookie").hexdigest()),
            lambda s: sessions.create_session(s, second, record(workflow, second), sha256(b"second-cookie").hexdigest()),
        )
        assert waited and isinstance(outcome, LinkAlreadyUsedError if case == "single_use" else SubjectChangedError)
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 1

    asyncio.run(scenario())


def test_general_access_can_start_again_without_recreating_identity(workflow):
    async def scenario():
        resolved = await resolve(workflow)
        first = await start(workflow, resolved)
        second = await start(workflow, resolved)
        assert first[1] != second[1] and first[1] is not None and second[1] is not None
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(ProjectSubject)) == 1
            assert await session.scalar(select(func.count()).select_from(ProjectSubjectToken)) == 2
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 2

    asyncio.run(scenario())


def test_account_transfer_migration_preserves_existing_subjects(database):
    revision = import_module("app.database.migrations.core.0004_subject_account_transfer")

    def migrate(connection):
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert connection.scalar(text("SELECT condeferrable FROM pg_constraint WHERE conname='uq_project_subjects_project_user'")) is False
            revision.upgrade()
            assert connection.execute(
                text("SELECT condeferrable, condeferred FROM pg_constraint WHERE conname='uq_project_subjects_project_user'")
            ).one() == (True, False)

    async def scenario():
        async with database() as session, session.begin():
            person = await create_subject(session, ANN)
        async with database.kw["bind"].begin() as connection:
            await connection.run_sync(migrate)
        async with database() as session:
            assert (await session.get(ProjectSubject, person.id)).user_id == ANN

    asyncio.run(scenario())


def test_account_and_browser_histories_merge_with_all_their_aliases(workflow):
    async def scenario():
        async with workflow.db() as session, session.begin():
            previous = await create_subject(session, ANN)
            anonymous = await create_subject(session)
            account_alias, browser_alias = await create_subject(session), await create_subject(session)
            target = await create_subject(session)
            await session.execute(update(ProjectSubject).where(ProjectSubject.id == target.id).values(contact_email="ann@x.io"))
            for alias, root in ((account_alias, previous), (browser_alias, anonymous)):
                await session.execute(update(ProjectSubject).where(ProjectSubject.id == alias.id).values(canonical_subject_id=root.id))
            old_hash = sha256(b"browser").hexdigest()
            await session.execute(
                insert(ProjectSubjectToken).values(
                    project_subject_id=browser_alias.id, token_hash=old_hash, expires_at=datetime.now(UTC) + timedelta(days=1)
                )
            )
            link = await invitation(session, target.id)
        resolved = await resolve(workflow, ANN, "browser", link)
        plan = workflow.access.verify(resolved.access.token).identity
        assert plan.operation == BindSubject(user_id=ANN, transfer_from=previous.id) and plan.anonymous_source == anonymous.id
        _, cookie = await start(workflow, resolved, ANN)
        assert cookie is not None
        async with workflow.db() as session:
            assert (await session.get(ProjectSubject, target.id)).user_id == ANN
            for source in (previous, anonymous, account_alias, browser_alias):
                changed = await session.get(ProjectSubject, source.id)
                assert changed.user_id is None and changed.canonical_subject_id == target.id
            assert await session.scalar(select(ProjectSubjectToken.revoked_at).where(ProjectSubjectToken.token_hash == old_hash)) is not None

    asyncio.run(scenario())


def test_racing_first_publications_create_one_key(database):
    def key(version: int) -> SurveyKeyVersion:
        return SurveyKeyVersion(
            survey_id=SURVEY,
            version=SurveyKeyVersionId(version),
            protocol_version=ProtocolVersion(1),
            public_key=b"k",
            wrapped_private_key=b"k",
            linkage_public_key=b"l",
            wrapped_linkage_private_key=b"l",
            encryption_kms_key_arn="arn",
            linkage_kms_key_arn="arn",
        )

    async def first(session):
        locked = await publishing.lock_for_publishing(session, SURVEY, 1)
        assert locked is not None and not locked.has_key and locked.next_key_version == 1
        await publishing.insert_key(session, key(locked.next_key_version))

    async def second(session):
        # Waits for the first publication's survey lock; its key columns were
        # read before that wait, so it tries to insert a key too.
        locked = await publishing.lock_for_publishing(session, SURVEY, 1)
        assert locked is not None
        await publishing.insert_key(session, key(locked.next_key_version))
        return (locked.has_key, locked.next_key_version), await session.scalar(select(func.count()).select_from(SurveyKeyVersion))

    async def scenario():
        async with database() as session, session.begin():
            await session.execute(
                text("insert into survey_versions (survey_id, version_number, status, revision, content) values (2, 1, 'draft', 0, '{}')")
            )
        return await race(database, first, second)

    waited, outcome = asyncio.run(scenario())
    assert waited and outcome == ((False, 1), 1)


@pytest.mark.parametrize("state", ["valid", "expired", "revoked", "other_project", "missing"])
def test_joined_identity_only_recognizes_live_tokens_in_the_entry_project(database, state):
    async def scenario():
        token_hash = uuid4().hex
        async with database() as session, session.begin():
            person = await create_subject(session, None, "browser")
            await session.execute(
                update(ProjectSubjectToken).where(ProjectSubjectToken.project_subject_id == person.id).values(token_hash=token_hash)
            )
            account = await create_subject(session, ANN, "account")
            link = await invitation(session)
            if state == "other_project":
                await session.execute(text("insert into projects (id, name, slug) overriding system value values (3, 'Other', 'other')"))
                await session.execute(update(ProjectSubject).where(ProjectSubject.id == person.id).values(project_id=ProjectId(3)))
            if state in ("expired", "revoked"):
                values = {"expires_at": datetime.now(UTC) - timedelta(days=1)} if state == "expired" else {"revoked_at": datetime.now(UTC)}
                await session.execute(update(ProjectSubjectToken).where(ProjectSubjectToken.token_hash == token_hash).values(**values))
            lookup = "missing" if state == "missing" else token_hash
            entry = await repository.get_entry(session, ANN, link.id, lookup)
            assert entry is not None
            for identity in (identity_of(entry),):
                assert identity.account_subject is not None and identity.account_subject.id == account.id
                if state == "valid":
                    assert identity.recognition is not None
                    assert identity.recognition.subject.id == person.id and identity.recognition.token_hash == token_hash
                else:
                    assert identity.recognition is None

    asyncio.run(scenario())


def test_resolution_query_follows_assigned_and_browser_aliases(database):
    async def scenario():
        async with database() as session, session.begin():
            target = await create_subject(session, ANN, "target")
            alias = await create_subject(session, None, "alias")
            await session.execute(update(ProjectSubject).where(ProjectSubject.id == alias.id).values(canonical_subject_id=target.id))
            link = await invitation(session, alias.id)
            token_hash = await session.scalar(select(ProjectSubjectToken.token_hash).where(ProjectSubjectToken.project_subject_id == alias.id))
            entry = await repository.get_entry(session, ANN, link.id, token_hash)
            assert entry is not None
            identity = identity_of(entry)
            recognition, account = identity.recognition, identity.account_subject
            assert entry.target is not None and recognition is not None and recognition.canonical is not None and account is not None
            assert entry.target.id == recognition.canonical.id == account.id == target.id
            assert recognition.subject.id == alias.id and entry.target.user_id == ANN

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kind,assigned,allowed",
    [
        ("general", False, True),
        ("general", True, False),
        ("private", False, False),
        ("private", True, True),
        ("authenticated", False, False),
        ("authenticated", True, True),
        ("unknown", False, False),
        ("unknown", True, False),
    ],
)
def test_database_enforces_link_assignment_for_direct_sql_writers(database, kind, assigned, allowed):
    async def scenario():
        async with database() as session, session.begin():
            person = await create_subject(session)
        statement = insert(SurveyLink).values(
            project_id=PROJECT,
            survey_id=SURVEY,
            name="Direct writer",
            token=uuid4().hex,
            assignment_source="manual",
            link_type=kind,
            assigned_subject_id=person.id if assigned else None,
        )
        if allowed:
            async with database() as session, session.begin():
                await session.execute(statement)
        else:
            with pytest.raises(IntegrityError) as failure:
                async with database() as session, session.begin():
                    await session.execute(statement)
            assert violated_constraint(failure.value) == "ck_survey_links_assignment"

    asyncio.run(scenario())


@pytest.mark.parametrize("change", ["require_assignment", "clear_assignment"])
def test_database_rejects_invalid_link_updates_without_changing_the_row(database, change):
    async def scenario():
        async with database() as session, session.begin():
            person = await create_subject(session)
            link = await invitation(session, person.id if change == "clear_assignment" else None)
        values = {"assigned_subject_id": None} if change == "clear_assignment" else {"link_type": "authenticated"}
        with pytest.raises(IntegrityError) as failure:
            async with database() as session, session.begin():
                await session.execute(update(SurveyLink).where(SurveyLink.id == link.id).values(**values))
        assert violated_constraint(failure.value) == "ck_survey_links_assignment"
        async with database() as session:
            stored = await session.get(SurveyLink, link.id)
            assert stored is not None
            assert stored.link_type == link.link_type and stored.assigned_subject_id == link.assigned_subject_id

    asyncio.run(scenario())


@pytest.mark.parametrize("resource", ["survey", "project"])
def test_a_submission_protects_its_survey_and_project_from_deletion(workflow, resource):
    async def scenario():
        await start(workflow, await resolve(workflow))
        expected = SurveyHasSubmissionsError if resource == "survey" else ProjectHasSubmissionsError
        with pytest.raises(expected) as raised:
            async with workflow.db() as session, session.begin():
                if resource == "survey":
                    await surveys.delete_survey(session, PROJECT, SURVEY)
                else:
                    await projects.delete_project(session, PROJECT)
        assert isinstance(raised.value.__cause__, IntegrityError)
        async with workflow.db() as session:
            assert await session.scalar(select(func.count()).select_from(SubmissionSession)) == 1
            assert await session.get(Survey, SURVEY) is not None

    asyncio.run(scenario())
