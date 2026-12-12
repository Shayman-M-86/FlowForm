"""Identity decisions are signed plans; planning never mutates subjects."""

from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import Row

from app.features.respondent.errors import SubjectResolutionError
from app.features.respondent.schemas import Recognition
from app.features.respondent.services import identity as service
from app.models.orm import ProjectSubject
from app.models.schema.types import SubjectId, UserId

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
    link = SimpleNamespace(assigned_subject_id=UUID(int=1), link_type="private") if assigned else None
    return service.plan_identity(user_id, row, link)  # type: ignore[arg-type]


def test_assigned_subject_is_used_and_recognition_is_planned():
    target = subject(1)
    resolved, plan = resolve(None, True, target)
    assert resolved == target.id and not plan.create and plan.rotate_recognition
    assert target.user_id is None


def test_assigned_subject_must_exist():
    with pytest.raises(SubjectResolutionError):
        resolve(None, True, None)


def test_account_subject_wins_over_the_browser():
    account, browser = subject(1, USER), subject(2)
    resolved, plan = resolve(USER, False, None, account, Recognition("old", browser, None))
    assert resolved == account.id and plan.rotate_recognition
    assert plan.merge == (browser.id,) and plan.revoke_token_hash == "old"
    assert browser.canonical_subject_id is None


def test_matching_browser_token_is_kept():
    browser = subject(2)
    resolved, plan = resolve(None, False, None, None, Recognition("old", browser, None))
    assert resolved == browser.id and not plan.rotate_recognition
    assert not plan.create and not plan.bind and not plan.merge


def test_browser_alias_resolves_to_its_canonical_and_plans_account_binding():
    alias, canonical = subject(2, canonical=3), subject(3)
    resolved, plan = resolve(USER, False, None, None, Recognition("old", alias, canonical))
    assert resolved == canonical.id and plan.bind and plan.rotate_recognition
    assert plan.revoke_token_hash == "old" and not plan.merge
    assert canonical.user_id is None


def test_browser_subject_of_another_account_plans_a_new_subject():
    browser = subject(2, OTHER)
    resolved, plan = resolve(USER, False, None, None, Recognition("old", browser, None))
    assert resolved != browser.id and plan.create and plan.subject_user_id == USER
    assert plan.rotate_recognition and plan.revoke_token_hash == "old" and not plan.merge
    assert browser.user_id == OTHER


def test_no_identity_plans_a_pregenerated_subject_and_browser_token():
    resolved, plan = resolve(None, False, None)
    assert isinstance(resolved, UUID) and plan.create and plan.subject_user_id is None
    assert plan.rotate_recognition
    assert len(plan.subject_code) == 16
