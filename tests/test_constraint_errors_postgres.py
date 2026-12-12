"""Repository translations against real PostgreSQL constraints on disposable tables."""

import asyncio
import os
from importlib import import_module
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import func, insert, literal, select, text
from sqlalchemy.exc import IntegrityError

from app.database.integrity import violated_constraint
from app.features.account import repository as account
from app.features.account.errors import AlreadyMemberError
from app.features.projects import errors as project_errors
from app.features.projects.repositories import projects, roles
from app.features.projects.schemas import (
    CreateProjectRequest,
    CreateRoleRequest,
    CreateSurveyRoleRequest,
    UpdateProjectRequest,
    UpdateRoleRequest,
    UpdateSurveyRoleRequest,
)
from app.features.subjects import repository as subjects
from app.features.subjects.errors import SubjectCodeConflictError
from app.features.surveys import errors as survey_errors
from app.features.surveys.repositories import surveys
from app.features.surveys.schemas import CreateSurveyRequest
from app.models.orm import ProjectMembership, ProjectSubject, Survey
from app.models.schema.types import ProjectId, SubjectId, SurveyId
from tests.test_respondents_postgres import ANN, BEN, PROJECT, SURVEY
from tests.test_respondents_postgres import database as database

pytestmark = pytest.mark.skipif(not os.environ.get("FLOWFORM_TEST_POSTGRES_URL"), reason="FLOWFORM_TEST_POSTGRES_URL is not set")


@pytest.mark.parametrize("kind", ["project", "project_role", "survey_role", "survey"])
def test_duplicate_creates_and_updates_raise_the_same_conflict(database, kind):
    async def scenario():
        async with database() as session, session.begin():
            # The shared fixture seeds explicit IDs without advancing these sequences.
            await session.execute(text("SELECT setval('projects_id_seq', 100), setval('surveys_id_seq', 100)"))
            if kind == "project":
                project = await projects.create_project(session, ANN, CreateProjectRequest(name="Other", slug="other"))

                def create(s):
                    return projects.create_project(s, ANN, CreateProjectRequest(name="Other", slug="other"))

                def update(s):
                    return projects.update_project(s, PROJECT, UpdateProjectRequest(slug=project.slug))

                expected = project_errors.ProjectSlugConflictError
            elif kind == "survey":
                await surveys.create_survey(session, ANN, PROJECT, CreateSurveyRequest(title="Other", visibility="public", public_slug="other"))

                def create(s):
                    return surveys.create_survey(s, ANN, PROJECT, CreateSurveyRequest(title="Other", visibility="public", public_slug="other"))

                def update(s):
                    return surveys.update_survey(s, PROJECT, SURVEY, {"public_slug": "other"})

                expected = survey_errors.SurveySlugConflictError
            else:
                create_data, update_data, expected = (
                    (CreateRoleRequest, UpdateRoleRequest, project_errors.ProjectRoleNameConflictError)
                    if kind == "project_role"
                    else (CreateSurveyRoleRequest, UpdateSurveyRoleRequest, project_errors.SurveyRoleNameConflictError)
                )
                creator, updater = getattr(roles, f"create_{kind}"), getattr(roles, f"update_{kind}")
                await creator(session, PROJECT, create_data(name="Taken"))
                role = await creator(session, PROJECT, create_data(name="Other"))

                def create(s):
                    return creator(s, PROJECT, create_data(name="Taken"))

                def update(s):
                    return updater(s, PROJECT, role.id, update_data(name="Taken"))

        for operation in (create, update):
            with pytest.raises(expected) as raised:
                async with database() as session, session.begin():
                    await operation(session)
            assert isinstance(raised.value.__cause__, IntegrityError)

    asyncio.run(scenario())


def test_a_missing_project_during_survey_creation_is_not_a_slug_conflict(database):
    async def scenario():
        with pytest.raises(IntegrityError) as raised:
            async with database() as session, session.begin():
                await surveys.create_survey(session, ANN, ProjectId(999), CreateSurveyRequest(title="Study"))
        assert violated_constraint(raised.value) == "surveys_project_id_fkey"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "constraint",
    [
        "uq_project_subjects_project_subject_code",
        "uq_project_subjects_project_user",
        "ck_project_subjects_alias_has_no_account",
        "fk_project_subjects_canonical_subject",
    ],
)
def test_only_a_subject_code_conflict_is_reported_as_a_subject_code_conflict(database, constraint):
    async def scenario():
        async with database() as session, session.begin():
            first = (
                await session.scalars(insert(ProjectSubject).values(project_id=PROJECT, user_id=ANN, subject_code="first").returning(ProjectSubject))
            ).one()
            second = (
                await session.scalars(insert(ProjectSubject).values(project_id=PROJECT, user_id=BEN, subject_code="second").returning(ProjectSubject))
            ).one()
        columns = {
            "uq_project_subjects_project_subject_code": {"subject_code": first.subject_code},
            "uq_project_subjects_project_user": {"user_id": ANN},
            "ck_project_subjects_alias_has_no_account": {"canonical_subject_id": first.id},
            "fk_project_subjects_canonical_subject": {"canonical_subject_id": uuid4(), "user_id": None},
        }[constraint]
        expected = SubjectCodeConflictError if constraint == "uq_project_subjects_project_subject_code" else IntegrityError
        with pytest.raises(expected) as raised:
            async with database() as session, session.begin():
                await subjects.update_subject(session, PROJECT, second.id, columns)
        error = raised.value.__cause__ if expected is SubjectCodeConflictError else raised.value
        assert isinstance(error, IntegrityError)
        assert violated_constraint(error) == constraint

    asyncio.run(scenario())


def test_an_existing_membership_raises_and_rolls_back(database):
    async def scenario():
        async with database() as session, session.begin():
            invitation = (await session.execute(select(literal(PROJECT).label("project_id"), literal(None).label("role_id")))).one()
            await account.insert_membership(session, ANN, invitation)
        with pytest.raises(AlreadyMemberError) as raised:
            async with database() as session, session.begin():
                await account.insert_membership(session, ANN, invitation)
        assert isinstance(raised.value.__cause__, IntegrityError)
        assert violated_constraint(raised.value.__cause__) == "uq_project_memberships_user_project"
        async with database() as session:
            assert await session.scalar(select(func.count()).select_from(ProjectMembership)) == 1

    asyncio.run(scenario())


def test_missing_rows_still_return_none_or_false(database):
    async def scenario():
        async with database() as session, session.begin():
            assert await projects.update_project(session, ProjectId(999), UpdateProjectRequest(name="Missing")) is None
            assert await surveys.update_survey(session, PROJECT, SurveyId(999), {"title": "Missing"}) is None
            assert await subjects.update_subject(session, PROJECT, SubjectId(uuid4()), {"name": "Missing"}) is None
            assert await projects.delete_project(session, ProjectId(999)) is False
            assert await surveys.delete_survey(session, PROJECT, SurveyId(999)) is False

    asyncio.run(scenario())


def test_the_constraint_rename_preserves_rows_and_the_unique_index(database):
    revision = import_module("app.database.migrations.core.0005_constraint_names")

    def migrate(connection):
        index = connection.scalar(text("SELECT conindid FROM pg_constraint WHERE conname = 'uq_surveys_public_slug'"))
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert connection.scalar(text("SELECT conindid FROM pg_constraint WHERE conname = 'surveys_public_slug_key'")) == index
            revision.upgrade()
            assert connection.scalar(text("SELECT conindid FROM pg_constraint WHERE conname = 'uq_surveys_public_slug'")) == index

    async def scenario():
        async with database.kw["bind"].begin() as connection:
            await connection.run_sync(migrate)
        async with database() as session:
            assert await session.scalar(select(Survey.title).where(Survey.id == SURVEY)) == "S"

    asyncio.run(scenario())
