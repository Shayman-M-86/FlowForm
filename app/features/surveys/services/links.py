"""Signed survey invitations travel in the respondent URL fragment with the welcome page."""

from time import time

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.email.service import EmailService
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro, welcome_page
from app.features.surveys.errors import (
    LinkNoRecipientError,
    LinkNotFoundError,
    LinkSubjectUnreachableError,
    SurveyNotFoundError,
)
from app.features.surveys.repositories import links as repository
from app.features.surveys.schemas import CreateLinkRequest, LinkResponse, LinkUrlResponse, UpdateLinkRequest
from app.helpers import require
from app.models.orm import SurveyLink
from app.models.schema.types import ProjectId, SurveyId, SurveyLinkId


def link_url(link: SurveyLink, respond_url: str, intro: SurveyIntro, invitations: SurveyInvitations) -> str:
    welcome = welcome_page(intro)
    invitation = invitations.sign(
        {
            "link_id": str(link.id),
            "project_id": link.project_id,
            "survey_id": link.survey_id,
            "require_authentication": link.require_authentication,
            "subject_id": str(link.assigned_subject_id) if link.assigned_subject_id is not None else None,
            "welcome": welcome.digest,
        },
        expires_at=int(link.expires_at.timestamp()) if link.expires_at is not None else int(time()) + invitations.lifetime_seconds,
    )
    return f"{respond_url}#invitation={invitation}&welcome={welcome.encoded}"


def read_link(link: SurveyLink, assigned_subject_email: str | None) -> LinkResponse:
    return LinkResponse(
        id=link.id,
        name=link.name,
        is_active=link.is_active,
        link_type="assigned" if link.assigned_subject_id else "general",
        require_authentication=link.require_authentication,
        assignment_source=link.assignment_source,
        assigned_subject_id=link.assigned_subject_id,
        assigned_subject_email=assigned_subject_email,
        expires_at=link.expires_at,
        completion_count=link.completion_count,
        emailed_at=link.emailed_at,
        created_at=link.created_at,
    )


def check_link(row: Row) -> None:
    """The link as written keeps the link rules. Each workflow writes first and
    checks what the write returned, so a refused change rolls back with its
    transaction. Authenticated assignments need a verifiable recipient."""
    link = row.SurveyLink
    if (
        link.require_authentication
        and link.assigned_subject_id is not None
        and row.assigned_subject_email is None
        and row.assigned_subject_user_id is None
    ):
        raise LinkSubjectUnreachableError


class SurveyLinkService(FeatureService):
    dependency_key = "survey_link_service"

    def __init__(self, email: EmailService, invitations: SurveyInvitations, site_url: str) -> None:
        self.email = email
        self.invitations = invitations
        self.respond_url = f"{site_url.rstrip('/')}/respond"

    async def intro(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> SurveyIntro:
        row = require(await repository.get_intro(session, project_id, survey_id), SurveyNotFoundError)
        return SurveyIntro(title=row.title, description=row.description)

    async def list_links(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[LinkResponse]:
        return [read_link(row.SurveyLink, row.assigned_subject_email) for row in await repository.list_links(session, project_id, survey_id)]

    async def get_url(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> LinkUrlResponse:
        link = require(await repository.get_link(session, project_id, survey_id, link_id), LinkNotFoundError)
        return LinkUrlResponse(url=link_url(link, self.respond_url, await self.intro(session, project_id, survey_id), self.invitations))

    async def create_link(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: CreateLinkRequest) -> LinkResponse:
        async with session.begin():
            row = await repository.insert_link(session, project_id, survey_id, data)
            check_link(row)
        return read_link(row.SurveyLink, row.assigned_subject_email)

    async def update_link(
        self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, data: UpdateLinkRequest
    ) -> LinkResponse:
        async with session.begin():
            row = require(
                await repository.update_link(session, project_id, survey_id, link_id, data.model_dump(exclude_unset=True)), LinkNotFoundError
            )
            if data.model_fields_set & {"assigned_subject_id", "require_authentication"}:
                check_link(row)
        return read_link(row.SurveyLink, row.assigned_subject_email)

    async def delete_link(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> None:
        async with session.begin():
            if not await repository.delete_link(session, project_id, survey_id, link_id):
                raise LinkNotFoundError

    async def send_email(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> LinkResponse:
        """Email the link's url to its assigned subject. ``emailed_at`` is set
        first and commits only once the email is sent, so a refused or failed
        send leaves it unset."""
        async with session.begin():
            row = require(await repository.mark_emailed(session, project_id, survey_id, link_id), LinkNotFoundError)
            recipient = require(row.assigned_subject_email, LinkNoRecipientError)
            intro = await self.intro(session, project_id, survey_id)
            link = row.SurveyLink
            await self.email.send(
                to=recipient,
                subject=f"You're invited to complete {intro.title}",
                template="survey_invite",
                recipient_name=None,
                survey_name=intro.title,
                survey_url=link_url(link, self.respond_url, intro, self.invitations),
                expires_at=link.expires_at,
            )
        return read_link(link, recipient)
