"""Named constraint translation preserves unrelated failures and their identity,
and each repository write names the errors its constraints mean."""

import asyncio
from uuid import UUID

import pytest
from asyncpg.exceptions import CheckViolationError, ForeignKeyViolationError, IntegrityConstraintViolationError, UniqueViolationError

from app.database.integrity import constraint_errors, violated_constraint
from app.features.account import repository as account
from app.features.projects import errors as project_errors
from app.features.projects.repositories import invitations, members, projects, roles
from app.features.projects.schemas import CreateRoleRequest, CreateSurveyRoleRequest, UpdateRoleRequest, UpdateSurveyRoleRequest
from app.features.subjects import repository as subjects
from app.features.surveys import errors as survey_errors
from app.features.surveys.repositories import links, surveys
from app.features.surveys.schemas import CreateLinkRequest
from app.models.orm import CoreBase
from app.models.schema.types import MembershipId, ProjectId, ProjectRoleId, SurveyId, SurveyLinkId, SurveyRoleId
from tests.conftest import connection, integrity_error

PROJECT, SURVEY = ProjectId(1), SurveyId(5)


def test_a_named_constraint_raises_the_mapped_error_with_its_database_cause():
    for driver in (CheckViolationError, ForeignKeyViolationError, UniqueViolationError):
        for failure in (ValueError, ValueError("specific failure")):
            error = integrity_error(driver, "known")
            with pytest.raises(ValueError) as raised, constraint_errors({"known": failure}):
                raise error
            assert raised.value.__cause__ is error
            if isinstance(failure, ValueError):
                assert raised.value is failure


def test_native_asyncpg_preserves_mapped_causes_and_unmapped_failures():
    error = ForeignKeyViolationError.new({"C": "23503", "n": "known"})
    with pytest.raises(ValueError) as mapped, constraint_errors({"known": ValueError}):
        raise error
    assert mapped.value.__cause__ is error

    with pytest.raises(ForeignKeyViolationError) as unmapped, constraint_errors({"other": ValueError}):
        raise error
    assert unmapped.value is error


def test_anything_else_is_re_raised_unchanged():
    for error in [
        UniqueViolationError(),
        UniqueViolationError("known"),
        integrity_error(UniqueViolationError, "unexpected"),
    ]:
        with pytest.raises(IntegrityConstraintViolationError) as raised, constraint_errors({"known": ValueError}):
            raise error
        assert raised.value is error and raised.value.__cause__ is None
    assert violated_constraint(UniqueViolationError()) is None
    other = RuntimeError("connection failed")
    with pytest.raises(RuntimeError) as raised, constraint_errors({"known": ValueError}):
        raise other
    assert raised.value is other


def test_every_translated_constraint_is_explicitly_named_in_the_orm():
    names = {constraint.name for table in CoreBase.metadata.tables.values() for constraint in table.constraints}
    for mapping in [
        account.MEMBERSHIP_CONSTRAINTS,
        invitations.MISSING_REFERENCE,
        members.MEMBER_CONSTRAINTS,
        members.MISSING_REFERENCE,
        projects.PROJECT_CONSTRAINTS,
        roles.ROLE_CONSTRAINTS,
        subjects.SUBJECT_CONSTRAINTS,
        links.CONSTRAINT_ERRORS,
        surveys.SURVEY_CONSTRAINTS,
    ]:
        assert mapping.keys() <= names


class Refusing:
    """A session whose every statement the database refuses on one constraint."""

    def __init__(self, error: IntegrityConstraintViolationError) -> None:
        self.error = error

    async def execute(self, statement, *args):
        raise self.error

    scalar = scalars = fetchval = fetchrow = execute


WRITES = [
    (
        lambda s: members.set_role(s, PROJECT, SURVEY, MembershipId(1), SurveyRoleId(3)),
        [
            (ForeignKeyViolationError, "fk_survey_membership_roles_survey_same_project", project_errors.SurveyNotFoundError),
            (ForeignKeyViolationError, "fk_survey_membership_roles_membership_same_project", project_errors.MemberNotFoundError),
            (ForeignKeyViolationError, "fk_survey_membership_roles_role_same_project", project_errors.SurveyRoleNotFoundError),
        ],
    ),
    (
        lambda s: surveys.delete_survey(s, PROJECT, SURVEY),
        [
            (ForeignKeyViolationError, "fk_submission_sessions_survey_same_project", survey_errors.SurveyHasSubmissionsError),
            (ForeignKeyViolationError, "fk_submission_sessions_version_same_survey", survey_errors.SurveyHasSubmissionsError),
            (ForeignKeyViolationError, "fk_submission_sessions_key_version_same_survey", survey_errors.SurveyHasSubmissionsError),
        ],
    ),
    *[
        (
            write,
            [
                (ForeignKeyViolationError, "fk_survey_links_assigned_subject_same_project", survey_errors.SubjectNotFoundError),
            ],
        )
        for write in [
            lambda s: links.insert_link(s, PROJECT, SURVEY, CreateLinkRequest(name="Wave")),
            lambda s: links.update_link(s, PROJECT, SURVEY, SurveyLinkId(UUID(int=1)), {"name": "Renamed"}),
        ]
    ],
    *[
        (write, [(UniqueViolationError, "uq_project_roles_project_name", project_errors.ProjectRoleNameConflictError)])
        for write in [
            lambda s: roles.create_project_role(s, PROJECT, CreateRoleRequest(name="Reviewer")),
            lambda s: roles.update_project_role(s, PROJECT, ProjectRoleId(3), UpdateRoleRequest(name="Reviewer")),
        ]
    ],
    *[
        (write, [(UniqueViolationError, "uq_survey_roles_project_id_name", project_errors.SurveyRoleNameConflictError)])
        for write in [
            lambda s: roles.create_survey_role(s, PROJECT, CreateSurveyRoleRequest(name="Reviewer")),
            lambda s: roles.update_survey_role(s, PROJECT, SurveyRoleId(3), UpdateSurveyRoleRequest(name="Reviewer")),
        ]
    ],
]


def test_repository_writes_translate_their_constraints_and_propagate_others():
    for write, constraints in WRITES:
        for driver, constraint, expected in [*constraints, (UniqueViolationError, "unexpected_constraint", IntegrityConstraintViolationError)]:
            error = integrity_error(driver, constraint)
            with pytest.raises(expected) as raised:
                asyncio.run(write(connection(Refusing(error))))
            if expected is IntegrityConstraintViolationError:
                assert raised.value is error and raised.value.__cause__ is not error
            else:
                assert raised.value.__cause__ is error, constraint
