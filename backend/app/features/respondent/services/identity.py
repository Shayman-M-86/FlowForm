"""Respondent access rules."""

from datetime import UTC, datetime

from app.features.respondent.errors import (
    AccountAssociationRequiredError,
    LinkAccountMismatchError,
    LinkAlreadyUsedError,
    LinkAuthRequiredError,
    LinkExpiredError,
    LinkInactiveError,
)
from app.features.respondent.repositories.resolution import Association, LinkedEntry
from app.models.schema.types import UserId


def access_account(user_id: UserId | None, link: LinkedEntry) -> UserId | None:
    if not link.require_authentication:
        return None
    if link.assigned_subject_id is not None and link.assigned_user_id is None:
        raise AccountAssociationRequiredError
    if user_id is None:
        raise LinkAuthRequiredError
    if link.assigned_user_id is not None and link.assigned_user_id != user_id:
        raise LinkAccountMismatchError
    return user_id


def validate_link(link: LinkedEntry | Association) -> None:
    if not link.is_active:
        raise LinkInactiveError

    if link.expires_at is not None and link.expires_at <= datetime.now(UTC):
        raise LinkExpiredError

    if link.assigned_subject_id is not None and link.completion_count:
        raise LinkAlreadyUsedError
