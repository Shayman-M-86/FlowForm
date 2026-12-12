"""Identity decisions are signed plans; planning never mutates subjects."""

from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import Row

from app.capabilities.survey_access.tokens import BindSubject, CreateSubject, ReuseSubject, RotateRecognition
from app.features.respondent.errors import SubjectResolutionError
from app.features.respondent.schemas import Recognition
from app.features.respondent.services import identity as service
from app.models.orm import ProjectSubject, SurveyLink
from app.models.schema.types import ProjectId, SubjectId, SurveyId, UserId

USER, OTHER = UserId(UUID(int=7)), UserId(UUID(int=8))


def subject(n, user_id=None, canonical=None) -> ProjectSubject:
    return cast(
        ProjectSubject,
        SimpleNamespace(
            id=SubjectId(UUID(int=n)),
            project_id=1,
            user_id=user_id,
            subject_code=f"subject-{n}",
            canonical_subject_id=SubjectId(UUID(int=canonical)) if canonical else None,
        ),
    )


def resolve(user_id, assigned, target, account=None, recognition=None):
    row = cast(
        Row,
        SimpleNamespace(
            target=target,
            account_subject=account,
            token_hash=recognition.token_hash if recognition else None,
            subject=recognition.subject if recognition else None,
            canonical=recognition.canonical if recognition else None,
        ),
    )
    link = (
        SurveyLink(
            project_id=ProjectId(1),
            survey_id=SurveyId(2),
            name="Assigned",
            token="link",
            assignment_source="manual",
            assigned_subject_id=SubjectId(UUID(int=1)),
            link_type="private",
        )
        if assigned
        else None
    )
    plan = service.plan_identity(user_id, row, link)
    return plan.subject_id, plan


def test_assigned_subject_is_used_and_recognition_is_planned():
    target = subject(1)
    resolved, plan = resolve(None, True, target)
    assert resolved == target.id and plan.operation == ReuseSubject(user_id=None, expected_owner=None)
    assert plan.recognition == RotateRecognition()
    assert target.user_id is None


def test_assigned_subject_must_exist():
    with pytest.raises(SubjectResolutionError):
        resolve(None, True, None)


def test_account_subject_wins_over_the_browser():
    account, browser = subject(1, USER), subject(2)
    resolved, plan = resolve(USER, False, None, account, Recognition("old", browser, None))
    assert resolved == account.id and plan.operation == ReuseSubject(user_id=USER, expected_owner=USER)
    assert plan.anonymous_source == browser.id and plan.recognition == RotateRecognition(revoke_token_hash="old")
    assert browser.canonical_subject_id is None


def test_matching_browser_token_is_kept():
    browser = subject(2)
    resolved, plan = resolve(None, False, None, None, Recognition("old", browser, None))
    assert resolved == browser.id and plan.recognition is None
    assert isinstance(plan.operation, ReuseSubject) and not plan.merge_sources


def test_browser_alias_resolves_to_its_canonical_and_plans_account_binding():
    alias, canonical = subject(2, canonical=3), subject(3)
    resolved, plan = resolve(USER, False, None, None, Recognition("old", alias, canonical))
    assert resolved == canonical.id and plan.operation == BindSubject(user_id=USER)
    assert plan.recognition == RotateRecognition(revoke_token_hash="old") and not plan.merge_sources
    assert canonical.user_id is None


def test_browser_subject_of_another_account_plans_a_new_subject():
    browser = subject(2, OTHER)
    resolved, plan = resolve(USER, False, None, None, Recognition("old", browser, None))
    assert resolved != browser.id and plan.operation == CreateSubject(user_id=USER)
    assert plan.recognition == RotateRecognition(revoke_token_hash="old") and not plan.merge_sources
    assert browser.user_id == OTHER


def test_no_identity_plans_a_pregenerated_subject_and_browser_token():
    resolved, plan = resolve(None, False, None)
    assert isinstance(resolved, UUID) and plan.operation == CreateSubject(user_id=None)
    assert plan.recognition == RotateRecognition()
    assert len(plan.subject_code) == 16


@pytest.mark.parametrize("caller,operation", [(None, ReuseSubject), (USER, ReuseSubject), (OTHER, CreateSubject)])
def test_browser_account_ownership_controls_reuse_without_merging_that_account(caller, operation):
    browser = subject(2, USER)
    resolved, plan = resolve(caller, False, None, recognition=Recognition("old", browser, None))
    assert type(plan.operation) is operation and not plan.merge_sources
    assert (resolved == browser.id) == (operation is ReuseSubject)


def test_private_assignment_merges_only_the_anonymous_browser_root():
    target, alias, browser = subject(1), subject(2, canonical=3), subject(3)
    resolved, plan = resolve(USER, True, target, recognition=Recognition("old", alias, browser))
    assert resolved == target.id and plan.operation == ReuseSubject(user_id=USER, expected_owner=None)
    assert plan.merge_sources == (browser.id,) and plan.anonymous_source == browser.id
    assert plan.recognition == RotateRecognition(revoke_token_hash="old")
