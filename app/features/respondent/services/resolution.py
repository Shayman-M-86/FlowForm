"""Respondent resolution: one transaction that checks a link or public survey,
establishes who is responding, and issues a survey access token that
submission start trusts instead of repeating these checks.

A link is named by the signed invitation from its url, so it is read by its
key; an invitation whose type or subject no longer match the link is stale and
answered as a missing link. The caller must be signed in to the assigned
account for an authenticated link; the first resolution binds that account to
the assigned subject, after checking the account's email against the
subject's. A private link answers as its assigned subject. A general link or
public survey answers as the caller's account subject, else the browser's
recognised subject, else a new subject. Every outcome reconciles browser
recognition. Resolution never consumes a link or creates a session.

The public survey catalogue lists every public survey, without store or
creator identifiers.
"""

from datetime import UTC, datetime

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.pagination import offset
from app.api.services import FeatureService
from app.capabilities.survey_access.tokens import SurveyAccess, SurveyAccessGrant
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.features.respondent.errors import LinkAuthRequiredError, LinkNotFoundError
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import (
    PublicSurvey,
    PublicSurveyPageResponse,
    ResolvedSurveyResponse,
    SurveyAccessToken,
    identity_of,
    survey_resolution,
)
from app.features.respondent.services.identity import bind_account, reconcile_recognition, resolve_subject, token_hash, validate_entry
from app.models.orm import ProjectSubject, Survey, SurveyLink
from app.models.schema.responses import from_row
from app.models.schema.types import Slug, SurveyVersionId, UserId


def hash_of(recognition_token: str | None) -> str | None:
    return token_hash(recognition_token) if recognition_token is not None else None


async def list_public_surveys(session: AsyncSession, page: int, page_size: int) -> PublicSurveyPageResponse:
    records = await repository.list_public(session, offset(page, page_size), page_size)
    total = await repository.count_public(session)
    return PublicSurveyPageResponse(items=[from_row(PublicSurvey, record) for record in records], total=total, page=page, page_size=page_size)


async def verify_account(session: AsyncSession, user_id: UserId, row: Row, token_hash: str | None) -> tuple[ProjectSubject, str | None]:
    """Bind an authenticated link's subject to the caller, then reconcile the browser."""
    subject = await bind_account(session, user_id, row)
    identity = identity_of(row)
    recognized, previous = identity.recognition, identity.account_subject
    if token_hash is not None and recognized is not None and previous is not None and previous.id != subject.id:
        # Binding merged an existing account subject. Re-read recognition so
        # reconciliation observes that write, including its new alias.
        recognized = await repository.get_recognition(session, subject.project_id, token_hash)
    return subject, await reconcile_recognition(session, subject, recognized)


class RespondentLinkService(FeatureService):
    dependency_key = "respondent_link_service"

    def __init__(self, invitations: SurveyInvitations, access: SurveyAccess) -> None:
        self.invitations = invitations
        self.access = access

    def grant(
        self, user_id: UserId | None, version_id: SurveyVersionId, survey: Survey, subject: ProjectSubject, link: SurveyLink | None
    ) -> SurveyAccessToken:
        issued = self.access.issue(
            SurveyAccessGrant(
                project_id=survey.project_id,
                survey_id=survey.id,
                version_id=version_id,
                subject_id=subject.id,
                user_id=user_id,
                link_id=link.id if link is not None else None,
                single_use=link is not None and link.assigned_subject_id is not None,
            ),
            link.expires_at if link is not None else None,
        )
        return SurveyAccessToken(token=issued.token, expires_at=datetime.fromtimestamp(issued.expires_at, UTC))

    # flowcheck: ignore[FF-C-004] the one authorisation step for links (see the route): its reach is the checks submission start relies on
    async def resolve_link(
        self, session: AsyncSession, user_id: UserId | None, invitation: str, recognition_token: str | None
    ) -> tuple[ResolvedSurveyResponse, str | None]:
        """The survey, published document and access token, and a new
        browser recognition token when the browser needs one."""
        claims = self.invitations.verify(invitation)
        token_hash = hash_of(recognition_token)
        async with session.begin():
            row = await repository.get_entry(session, user_id, claims.project_id, claims.survey_id, claims.link_id, token_hash)
            if row is None:
                raise LinkNotFoundError
            link, survey = row.SurveyLink, row.Survey
            if (link.link_type, link.assigned_subject_id) != (claims.link_type, claims.subject_id):
                raise LinkNotFoundError
            published = validate_entry(survey, row.SurveyVersion, row.content_json, link)
            if link.link_type == "authenticated":
                if user_id is None:
                    raise LinkAuthRequiredError
                subject, recognition = await verify_account(session, user_id, row, token_hash)
            else:
                subject, recognition = await resolve_subject(
                    session, user_id, survey.project_id, link.assigned_subject_id, row.target, identity_of(row)
                )
            resolved = survey_resolution(survey, published, self.grant(user_id, published.version_id, survey, subject, link))
        return resolved, recognition

    # flowcheck: ignore[FF-C-004] the one authorisation step for public surveys (see the route): its reach is the checks submission start relies on
    async def resolve_public(
        self, session: AsyncSession, user_id: UserId | None, public_slug: Slug, recognition_token: str | None
    ) -> tuple[ResolvedSurveyResponse, str | None]:
        """A public survey's published document and access token, and a new
        browser recognition token when the browser needs one."""
        token_hash = hash_of(recognition_token)
        async with session.begin():
            row = await repository.get_public_entry(session, user_id, public_slug, token_hash)
            if row is None:
                raise LinkNotFoundError
            survey = row.Survey
            published = validate_entry(survey, row.SurveyVersion, row.content_json, None)
            subject, recognition = await resolve_subject(session, user_id, survey.project_id, None, None, identity_of(row))
            resolved = survey_resolution(survey, published, self.grant(user_id, published.version_id, survey, subject, None))
        return resolved, recognition
