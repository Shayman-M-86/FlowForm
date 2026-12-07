"""Survey link workflows. A general link is open to anyone holding it; private
and authenticated links are assigned to one subject of the project, who need
not be a participant but must be reachable: it has an email address or an
account. A private survey is reached only through assigned links.

The link's random token is its bearer credential: clients see it only inside
the link's respondent ``url``."""

from secrets import token_urlsafe

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.email.service import EmailService
from app.features.survey_links import repository
from app.features.survey_links.errors import (
    LinkAssignmentError,
    LinkNoRecipientError,
    LinkNotFoundError,
    LinkSubjectUnreachableError,
    PrivateSurveyGeneralLinkError,
)
from app.features.survey_links.schemas import CreateLinkRequest, LinkRead, UpdateLinkRequest
from app.models.schema.types import ProjectId, SurveyId, SurveyLinkId


def check_link(row: Row, assigning: bool) -> None:
    """The link as written keeps the link rules. Each workflow writes first and
    checks what the write returned, so a refused change rolls back with its
    transaction. Reachability is checked only when the subject is being assigned."""
    link = row.SurveyLink
    if (link.link_type == "general") != (link.assigned_subject_id is None):
        raise LinkAssignmentError
    if row.survey_visibility == "private" and link.link_type == "general":
        raise PrivateSurveyGeneralLinkError
    if assigning and link.assigned_subject_id is not None and row.assigned_subject_email is None and row.assigned_subject_user_id is None:
        raise LinkSubjectUnreachableError


class SurveyLinkService(FeatureService):
    dependency_key = "survey_link_service"

    def __init__(self, email: EmailService, site_url: str) -> None:
        self.email = email
        self.respond_url = f"{site_url.rstrip('/')}/respond/"

    def read(self, row: Row) -> LinkRead:
        link = row.SurveyLink
        return LinkRead(
            id=link.id,
            name=link.name,
            url=self.respond_url + link.token,
            is_active=link.is_active,
            link_type=link.link_type,
            assignment_source=link.assignment_source,
            assigned_subject_id=link.assigned_subject_id,
            assigned_subject_email=row.assigned_subject_email,
            expires_at=link.expires_at,
            used_at=link.used_at,
            emailed_at=link.emailed_at,
            created_at=link.created_at,
        )

    async def list_links(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[LinkRead]:
        return [self.read(row) for row in await repository.list_links(session, project_id, survey_id)]

    async def create_link(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: CreateLinkRequest) -> LinkRead:
        async with session.begin():
            row = await repository.insert_link(session, project_id, survey_id, data, token_urlsafe(32))
            check_link(row, assigning=True)
        return self.read(row)

    async def update_link(
        self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, data: UpdateLinkRequest
    ) -> LinkRead:
        async with session.begin():
            row = await repository.update_link(session, project_id, survey_id, link_id, data.model_dump(exclude_unset=True))
            if row is None:
                raise LinkNotFoundError
            check_link(row, assigning="assigned_subject_id" in data.model_fields_set)
        return self.read(row)

    async def delete_link(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> None:
        async with session.begin():
            if not await repository.delete_link(session, project_id, survey_id, link_id):
                raise LinkNotFoundError

    async def send_email(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> LinkRead:
        """Email the link to its assigned subject. ``emailed_at`` is set first and
        commits only once the email is sent, so a refused or failed send leaves it unset."""
        async with session.begin():
            row = await repository.mark_emailed(session, project_id, survey_id, link_id)
            if row is None:
                raise LinkNotFoundError
            link = self.read(row)
            await self.email_link(link, row.survey_title)
        return link

    async def email_link(self, link: LinkRead, survey_title: str) -> None:
        if link.assigned_subject_email is None:
            raise LinkNoRecipientError
        await self.email.send(
            to=link.assigned_subject_email,
            subject=f"You're invited to complete {survey_title}",
            template="survey_invite",
            recipient_name=None,
            survey_name=survey_title,
            survey_url=link.url,
            expires_at=link.expires_at,
        )
