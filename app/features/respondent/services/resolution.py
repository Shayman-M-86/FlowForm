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
from app.features.respondent.errors import LinkNotFoundError
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import (
    PublicSurvey,
    PublicSurveyPageResponse,
    ResolvedSurveyResponse,
    SurveyAccessToken,
    survey_resolution,
)
from app.features.respondent.services.identity import plan_identity, token_hash, validate_entry
from app.helpers import encode_base64url
from app.models.orm import SurveyLink
from app.models.schema.responses import from_row
from app.models.schema.types import Slug, UserId


def hash_of(recognition_token: str | None) -> str | None:
    return token_hash(recognition_token) if recognition_token is not None else None


async def list_public_surveys(session: AsyncSession, page: int, page_size: int) -> PublicSurveyPageResponse:
    records = await repository.list_public(session, offset(page, page_size), page_size)
    total = await repository.count_public(session)
    return PublicSurveyPageResponse(items=[from_row(PublicSurvey, record) for record in records], total=total, page=page, page_size=page_size)


class RespondentLinkService(FeatureService):
    dependency_key = "respondent_link_service"

    def __init__(self, invitations: SurveyInvitations, access: SurveyAccess) -> None:
        self.invitations = invitations
        self.access = access

    def grant(self, user_id: UserId | None, cache: SurveyPublicKeyCache, row: Row, link: SurveyLink | None) -> SurveyAccessToken:
        """Sign access to the entry's published version, caching its survey's public keys."""
        survey = row.Survey
        subject_id, identity = plan_identity(user_id, row, link)
        definitions, key = row.SurveyVersion.answer_definitions, row.SurveyKeyVersion
        if definitions is None:
            raise UnsupportedDefinitionError
        if key is None:
            raise SubmissionUnavailable("The survey has no active encryption key")
        digest = cache.insert(survey.id, key.version, key.protocol_version, key.public_key, key.linkage_public_key)
        token, expires_at = self.access.issue(
            SurveyAccessGrant(
                project_id=survey.project_id,
                survey_id=survey.id,
                version_id=row.SurveyVersion.id,
                subject_id=subject_id,
                identity=identity,
                response_store_id=survey.default_response_store_id,
                user_id=user_id,
                link_id=link.id if link is not None else None,
                single_use=link is not None and link.assigned_subject_id is not None,
                assigned_subject_id=link.assigned_subject_id if link is not None else None,
                key_version=key.version,
                public_keys_digest=encode_base64url(digest),
                answer_definitions=definitions,
            ),
            link.expires_at if link is not None else None,
        )
        return SurveyAccessToken(token=token, expires_at=datetime.fromtimestamp(expires_at, UTC))

    async def resolve_link(
        self, session: AsyncSession, user_id: UserId | None, cache: SurveyPublicKeyCache, invitation: str, recognition_token: str | None
    ) -> ResolvedSurveyResponse:
        """The document and signed identity plan, with no database mutations."""
        claims = self.invitations.verify(invitation)
        token_hash = hash_of(recognition_token)
        async with session.begin():
            row = await repository.get_entry(session, user_id, claims.link_id, token_hash)
            if row is None:
                raise LinkNotFoundError
            link, survey = row.SurveyLink, row.Survey
            if (link.link_type, link.assigned_subject_id) != (claims.link_type, claims.subject_id):
                raise LinkNotFoundError
            published = validate_entry(survey, row.SurveyVersion, row.content_json, link)
            return survey_resolution(survey, published, self.grant(user_id, cache, row, link))

    async def resolve_public(
        self, session: AsyncSession, user_id: UserId | None, cache: SurveyPublicKeyCache, public_slug: Slug, recognition_token: str | None
    ) -> ResolvedSurveyResponse:
        """A public survey's published document and access token, and a new
        browser recognition token when the browser needs one."""
        token_hash = hash_of(recognition_token)
        async with session.begin():
            row = await repository.get_public_entry(session, user_id, public_slug, token_hash)
            if row is None:
                raise LinkNotFoundError
            survey = row.Survey
            published = validate_entry(survey, row.SurveyVersion, row.content_json, None)
            return survey_resolution(survey, published, self.grant(user_id, cache, row, None))
