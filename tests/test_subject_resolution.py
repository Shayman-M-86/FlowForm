"""Which subject a session start resolves to, and the identity writes that follow."""

import asyncio
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest

from app.features.respondent.errors import SubjectResolutionError
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import Identity, Recognition
from app.features.respondent.services import identity as service
from app.models.orm import ProjectSubject

USER, OTHER = 7, 8


def subject(n, user_id=None, canonical=None) -> ProjectSubject:
    """A stand-in with the subject columns resolution reads."""
    return cast(
        ProjectSubject,
        SimpleNamespace(id=UUID(int=n), project_id=1, user_id=user_id, canonical_subject_id=UUID(int=canonical) if canonical else None),
    )


@pytest.fixture
def writes(monkeypatch):
    calls = []

    async def record(name, *args):
        calls.append((name, *args[1:]))

    async def create_recognized_subject(session, user_id, project_id, code, token_hash, expires_at):
        calls.append(("create", user_id))
        return subject(99, user_id)

    monkeypatch.setattr(repository, "create_recognized_subject", create_recognized_subject)
    for name in ("attach_account", "merge_subject", "revoke_recognition", "insert_recognition"):
        monkeypatch.setattr(repository, name, lambda *args, name=name: record(name, *args))
    return calls


def resolve(user_id, assigned, target, account=None, recognition=None):
    identity = Identity(account_subject=account, recognition=recognition)
    return asyncio.run(service.resolve_subject(None, user_id, 1, UUID(int=1) if assigned else None, target, identity))  # type: ignore[arg-type]


def names(calls):
    return [call[0] for call in calls]


def test_assigned_subject_is_used_and_recognized(writes):
    target = subject(1)
    resolved, token = resolve(None, True, target)
    assert resolved is target and token is not None and names(writes) == ["insert_recognition"]


@pytest.mark.parametrize("target", [None, subject(1, canonical=2)])
def test_assigned_subject_must_be_canonical(writes, target):
    with pytest.raises(SubjectResolutionError):
        resolve(None, True, target)


def test_account_subject_wins_over_the_browser(writes):
    account, browser = subject(1, USER), subject(2)
    resolved, token = resolve(USER, False, None, account, Recognition("old", browser, None))
    assert resolved is account and token is not None
    assert names(writes) == ["merge_subject", "revoke_recognition", "insert_recognition"]


def test_matching_browser_token_is_kept(writes):
    browser = subject(2)
    resolved, token = resolve(None, False, None, None, Recognition("old", browser, None))
    assert resolved is browser and token is None and writes == []


def test_browser_alias_resolves_to_its_canonical_and_gains_the_account(writes):
    alias, canonical = subject(2, canonical=3), subject(3)
    resolved, token = resolve(USER, False, None, None, Recognition("old", alias, canonical))
    assert resolved is canonical and token is not None
    assert names(writes) == ["attach_account", "revoke_recognition", "insert_recognition"]


def test_browser_subject_of_another_account_starts_a_new_subject(writes):
    browser = subject(2, OTHER)
    resolved, token = resolve(USER, False, None, None, Recognition("old", browser, None))
    assert resolved.id == UUID(int=99) and token is not None
    assert writes == [("create", USER), ("revoke_recognition", "old")]


def test_no_identity_starts_a_new_subject(writes):
    resolved, token = resolve(None, False, None)
    assert resolved.id == UUID(int=99) and token is not None and writes == [("create", None)]


def test_browser_canonical_that_is_itself_an_alias_is_refused(writes):
    with pytest.raises(SubjectResolutionError):
        resolve(None, False, None, None, Recognition("old", subject(2, canonical=3), subject(3, canonical=4)))
