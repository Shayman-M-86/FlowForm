"""One database read authorises an entry and signs the work submission start will execute."""

from datetime import UTC, datetime

from flowform_cache import SurveyPublicKeyCache
from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.pagination import offset
from app.api.services import FeatureService
from app.capabilities.encryption.errors import SubmissionUnavailable, UnsupportedDefinitionError
from app.capabilities.survey_access.tokens import SurveyAccess, SurveyAccessGrant
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.database.integrity import constraint_errors
from app.features.respondent.errors import LinkAccountMismatchError, LinkEmailMismatchError, LinkEmailRequiredError, LinkNotFoundError
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import (
    PublicSurvey,
    PublicSurveyPageResponse,
    ResolvedSurveyResponse,
    SurveyAccessToken,
    survey_resolution,
)
from app.features.respondent.services.identity import access_account, validate_entry, validate_link
from app.helpers import encode_base64url, require
from app.models.orm import SurveyLink
from app.models.schema.responses import from_row
from app.models.schema.types import Slug, UserId


async def list_public_surveys(session: AsyncSession, page: int, page_size: int) -> PublicSurveyPageResponse:
    records = await repository.list_public(session, offset(page, page_size), page_size)
    total = await repository.count_public(session)
    return PublicSurveyPageResponse(items=[from_row(PublicSurvey, record) for record in records], total=total, page=page, page_size=page_size)


class RespondentLinkService(FeatureService):
    dependency_key = "respondent_link_service"

    def __init__(self, invitations: SurveyInvitations, access: SurveyAccess) -> None:
        self.invitations = invitations
        self.access = access

    def resolve(self, user_id: UserId | None, cache: SurveyPublicKeyCache, row: Row, link: SurveyLink | None) -> ResolvedSurveyResponse:
        """Sign access to the entry's published version, caching its survey's public keys."""
        survey = row.Survey
        published = validate_entry(survey, row.SurveyVersion, row.content_json)
        definitions = require(row.SurveyVersion.answer_definitions, UnsupportedDefinitionError)
        key = require(row.SurveyKeyVersion, SubmissionUnavailable("The survey has no active encryption key"))
        digest = cache.insert(survey.id, key.version, key.protocol_version, key.public_key, key.linkage_public_key)
        token, expires_at = self.access.issue(
            SurveyAccessGrant(
                project_id=survey.project_id,
                survey_id=survey.id,
                version_id=row.SurveyVersion.id,
                user_id=user_id,
                response_store_id=survey.default_response_store_id,
                link_id=link.id if link is not None else None,
                assigned_subject_id=link.assigned_subject_id if link is not None else None,
                key_version=key.version,
                public_keys_digest=encode_base64url(digest),
                answer_definitions=definitions,
            ),
            link.expires_at if link is not None else None,
        )
        access = SurveyAccessToken(token=token, expires_at=datetime.fromtimestamp(expires_at, UTC))
        return survey_resolution(survey, published, access)

    async def resolve_link(
        self, session: AsyncSession, user_id: UserId | None, cache: SurveyPublicKeyCache, invitation: str
    ) -> ResolvedSurveyResponse:
        claims = self.invitations.verify(invitation)
        async with session.begin():
            row = require(await repository.get_entry(session, claims.link_id), LinkNotFoundError)
            validate_link(row.SurveyLink, claims)
            account = access_account(user_id, row.assigned_user_id, row.SurveyLink)
            return self.resolve(account, cache, row, row.SurveyLink)

    async def associate(self, session: AsyncSession, user_id: UserId, invitation: str) -> None:
        claims = self.invitations.verify(invitation)
        async with session.begin():
            row = require(await repository.association(session, user_id, claims.link_id), LinkNotFoundError)
            validate_link(row.SurveyLink, claims)
            subject = row.ProjectSubject
            if subject.user_id == user_id:
                return
            if subject.user_id is not None or subject.canonical_subject_id is not None:
                raise LinkAccountMismatchError
            if not subject.contact_email:
                raise LinkEmailRequiredError
            if not row.email_verified or row.email.casefold() != subject.contact_email.casefold():
                raise LinkEmailMismatchError
            with constraint_errors({"uq_project_subjects_project_user": LinkAccountMismatchError}):
                await repository.associate_account(session, user_id, subject.id)

    async def resolve_public(self, session: AsyncSession, cache: SurveyPublicKeyCache, public_slug: Slug) -> ResolvedSurveyResponse:
        async with session.begin():
            row = require(await repository.get_public_entry(session, public_slug), LinkNotFoundError)
            return self.resolve(None, cache, row, None)
