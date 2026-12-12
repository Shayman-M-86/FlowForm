"""Named constraint translation preserves unrelated failures and their identity."""

import pytest
from asyncpg.exceptions import CheckViolationError, ForeignKeyViolationError, UniqueViolationError
from sqlalchemy.exc import IntegrityError

from app.database.integrity import constraint_errors, violated_constraint
from app.features.account import repository as account
from app.features.projects.repositories import invitations, members, projects, roles
from app.features.respondent.repositories import sessions
from app.features.subjects import repository as subjects
from app.features.surveys.repositories import links, surveys
from app.models.orm import CoreBase


@pytest.mark.parametrize("driver", [CheckViolationError, ForeignKeyViolationError, UniqueViolationError])
@pytest.mark.parametrize("instance", [False, True])
def test_a_named_constraint_raises_the_mapped_error_with_its_database_cause(driver, instance):
    cause = driver("database refused")
    cause.constraint_name = "known"  # type: ignore[arg-type]
    original = Exception()
    original.__cause__ = cause
    error = IntegrityError("write", {}, original)
    failure = ValueError("specific failure") if instance else ValueError

    with pytest.raises(ValueError) as raised, constraint_errors({"known": failure}):
        raise error

    assert raised.value.__cause__ is error
    if instance:
        assert raised.value is failure


@pytest.mark.parametrize("origin", [None, Exception("known")])
def test_unrecognized_driver_errors_are_re_raised_unchanged(origin):
    error = IntegrityError("write", {}, origin)
    with pytest.raises(IntegrityError) as raised, constraint_errors({"known": ValueError}):
        raise error
    assert raised.value is error
    assert raised.value.__cause__ is None
    assert violated_constraint(error) is None


def test_an_unmapped_constraint_is_re_raised_without_a_self_cause():
    cause = UniqueViolationError("known")
    cause.constraint_name = "unexpected"  # type: ignore[arg-type]
    original = Exception()
    original.__cause__ = cause
    error = IntegrityError("write", {}, original)
    with pytest.raises(IntegrityError) as raised, constraint_errors({"known": ValueError}):
        raise error
    assert raised.value is error
    assert raised.value.__cause__ is None


def test_other_exceptions_pass_through():
    error = RuntimeError("connection failed")
    with pytest.raises(RuntimeError) as raised, constraint_errors({"known": ValueError}):
        raise error
    assert raised.value is error


@pytest.mark.parametrize(
    "mapping",
    [
        account.MEMBERSHIP_CONSTRAINTS,
        invitations.MISSING_REFERENCE,
        members.MEMBER_CONSTRAINTS,
        members.MISSING_REFERENCE,
        projects.PROJECT_CONSTRAINTS,
        roles.ROLE_CONSTRAINTS,
        sessions.SUBJECT_CONSTRAINTS,
        subjects.SUBJECT_CONSTRAINTS,
        links.CONSTRAINT_ERRORS,
        surveys.SURVEY_CONSTRAINTS,
    ],
)
def test_every_translated_constraint_is_explicitly_named_in_the_orm(mapping):
    names = {constraint.name for table in CoreBase.metadata.tables.values() for constraint in table.constraints}
    assert mapping.keys() <= names
