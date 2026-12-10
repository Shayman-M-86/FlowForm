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
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.capabilities.survey_access.tokens import SurveyAccess, SurveyAccessGrant
from app.features.respondent.errors import SubjectChangedError
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.repositories import sessions
from app.features.respondent.schemas import identity_of
from app.features.respondent.services import resolution as links
from app.features.surveys.repositories import publishing
from app.models.orm import CoreBase, ProjectSubject, ProjectSubjectToken, ResponseStore, Survey, SurveyKeyVersion, SurveyLink, SurveyVersion
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyKeyVersionId, SurveyLinkId, SurveyVersionId, UserId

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
        return (await create_subject(session, user, uuid4().hex[:12])).id


async def create_subject(session, user, code):
    return await repository.create_recognized_subject(session, user, PROJECT, code, uuid4().hex, datetime.now(UTC) + timedelta(days=1))


async def account_subject(session, user):
    return await session.scalar(select(ProjectSubject).where(ProjectSubject.project_id == PROJECT, ProjectSubject.user_id == user))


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
            owner = await account_subject(session, ANN)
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
            return result, await account_subject(session, ANN), shared

    (waited, outcome), owner, shared = asyncio.run(scenario())
    assert waited and isinstance(outcome, SubjectChangedError)
    assert owner is not None and owner.id == shared


def test_one_account_gets_one_subject_when_created_twice_at_once(database):
    async def scenario():
        return await race(
            database,
            lambda s: create_subject(s, ANN, "first"),
            lambda s: create_subject(s, ANN, "second"),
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


def test_racing_first_publications_create_one_key(database):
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


@pytest.mark.parametrize("state", ["valid", "expired", "revoked", "other_project", "missing"])
def test_joined_identity_only_recognizes_live_tokens_in_the_entry_project(database, state):
    async def scenario():
        token_hash = uuid4().hex
        async with database() as session, session.begin():
            person = await repository.create_recognized_subject(session, None, PROJECT, "browser", token_hash, datetime.now(UTC) + timedelta(days=1))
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
            await repository.merge_subject(session, PROJECT, alias.id, target.id)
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


def test_verification_rereads_browser_identity_after_account_consolidation(database):
    async def scenario():
        async with database() as session, session.begin():
            previous = await create_subject(session, ANN, "previous")
            target = await create_subject(session, None, "invited")
            await session.execute(update(ProjectSubject).where(ProjectSubject.id == target.id).values(contact_email="ann@x.io"))
            link = await invitation(session, target.id)
            # Use a known raw browser token for the existing account subject.
            await repository.insert_recognition(session, previous.id, sha256(b"browser").hexdigest(), datetime.now(UTC) + timedelta(days=1))
            link_id, previous_id, target_id = link.id, previous.id, target.id
        async with database() as session, session.begin():
            token_hash = sha256(b"browser").hexdigest()
            row = await repository.get_entry(session, ANN, link_id, token_hash)
            assert row is not None
            _, new_token = await links.verify_account(session, ANN, row, token_hash)
            assert new_token is not None
        async with database() as session:
            account = await account_subject(session, ANN)
            alias = await session.get(ProjectSubject, previous_id)
            assert account.id == target_id and alias.user_id is None and alias.canonical_subject_id == target_id
            assert await repository.get_recognition(session, PROJECT, sha256(b"browser").hexdigest()) is None
            recognized = await repository.get_recognition(session, PROJECT, sha256(new_token.encode()).hexdigest())
            assert recognized is not None
            assert recognized.subject.id == target_id

    asyncio.run(scenario())


def test_failed_recognition_insert_does_not_leave_a_new_subject(database):
    async def scenario():
        async with database() as session, session.begin():
            await create_subject(session, None, "existing")
            token_hash = await session.scalar(select(ProjectSubjectToken.token_hash))
        with pytest.raises(IntegrityError):
            async with database() as session, session.begin():
                await repository.create_recognized_subject(session, None, PROJECT, "must-rollback", token_hash, datetime.now(UTC) + timedelta(days=1))
        async with database() as session:
            assert await session.scalar(select(func.count()).select_from(ProjectSubject).where(ProjectSubject.subject_code == "must-rollback")) == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("active_store", [False, True])
def test_start_query_reads_current_dependencies_for_the_pinned_grant(database, active_store):
    async def scenario():
        async with database() as session, session.begin():
            store_id = await session.scalar(
                insert(ResponseStore)
                .values(
                    project_id=PROJECT, name="Responses", store_type="platform", connection_reference={"bind_key": "response"}, is_active=active_store
                )
                .returning(ResponseStore.id)
            )
            await session.execute(update(Survey).where(Survey.id == SURVEY).values(default_response_store_id=store_id))
            for version in (1, 2):
                await session.execute(
                    insert(SurveyKeyVersion).values(
                        survey_id=SURVEY,
                        version=version,
                        protocol_version=1,
                        public_key=b"k",
                        wrapped_private_key=b"k",
                        wrapped_linkage_key=b"k",
                        encryption_kms_key_arn="arn",
                        linkage_kms_key_arn="arn",
                        retired_at=datetime.now(UTC) if version == 1 else None,
                    )
                )
            respondent = await create_subject(session, None, "respondent")
            version_id = await session.scalar(
                insert(SurveyVersion)
                .values(survey_id=SURVEY, version_number=1, status="archived", answer_definitions="compiled")
                .returning(SurveyVersion.id)
            )
            access = SurveyAccess(SecretStr("s" * 32))
            issued = access.issue(
                SurveyAccessGrant(
                    project_id=PROJECT,
                    survey_id=SURVEY,
                    version_id=SurveyVersionId(version_id),
                    subject_id=respondent.id,
                    user_id=None,
                    link_id=None,
                    single_use=False,
                ),
                None,
            )
            entry = await sessions.get_start_context(session, access.verify(issued[0]))
            assert entry is not None
            definitions, store, key, code = entry
            assert definitions == "compiled" and code == respondent.subject_code
            assert key is not None and key.version == 2
            assert (store is not None) is active_store
            await session.execute(update(SurveyVersion).where(SurveyVersion.id == version_id).values(deleted_at=datetime.now(UTC)))
            assert await sessions.get_start_context(session, access.verify(issued[0])) is None

    asyncio.run(scenario())
