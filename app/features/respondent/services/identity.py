"""Respondent access rules."""

from datetime import UTC, datetime

from app.capabilities.survey_invitations.tokens import InvitationClaims
from app.features.respondent.errors import (
    AccountAssociationRequiredError,
    LinkAccountMismatchError,
    LinkAlreadyUsedError,
    LinkAuthRequiredError,
    LinkExpiredError,
    LinkInactiveError,
    LinkNotFoundError,
    SurveyNoResponseStoreError,
    SurveyNotPublishedError,
)
from app.features.respondent.schemas import PublishedVersion
from app.models.orm import Survey, SurveyLink, SurveyVersion
from app.models.schema.responses import stored_document
from app.models.schema.types import UserId


def access_account(user_id: UserId | None, assigned_user_id: UserId | None, link: SurveyLink) -> UserId | None:
    if not link.require_authentication:
        return None
    if link.assigned_subject_id is not None and assigned_user_id is None:
        raise AccountAssociationRequiredError
    if user_id is None:
        raise LinkAuthRequiredError
    if assigned_user_id is not None and assigned_user_id != user_id:
        raise LinkAccountMismatchError
    return user_id


def validate_link(link: SurveyLink, claims: InvitationClaims) -> None:
    if (link.project_id, link.survey_id, link.assigned_subject_id, link.require_authentication) != (
        claims.project_id,
        claims.survey_id,
        claims.subject_id,
        claims.require_authentication,
    ):
        raise LinkNotFoundError
    if not link.is_active:
        raise LinkInactiveError

    if link.expires_at is not None and link.expires_at <= datetime.now(UTC):
        raise LinkExpiredError

    if link.assigned_subject_id is not None and link.completion_count:
        raise LinkAlreadyUsedError


def validate_entry(survey: Survey, version: SurveyVersion | None, content_json: str | None) -> PublishedVersion:
    if version is None or version.status != "published" or version.deleted_at is not None or content_json is None:
        raise SurveyNotPublishedError
    if survey.default_response_store_id is None:
        raise SurveyNoResponseStoreError
    return PublishedVersion(version_id=version.id, content=stored_document(content_json))
