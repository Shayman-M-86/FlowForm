"""Survey link queries, each scoped to the link's survey and project. Link queries return the link with its assigned
subject's reachability. A link's url is built from ``get_link`` and ``get_intro``."""

from typing import Any

from sqlalchemy import Row, delete, func, insert, select, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.integrity import constraint_errors
from app.features.surveys.errors import LinkInUseError, SubjectNotFoundError
from app.features.surveys.schemas import CreateLinkRequest
from app.models.orm import ProjectSubject, SubmissionSession, Survey, SurveyLink, SurveyVersion
from app.models.schema.types import ProjectId, SurveyId, SurveyLinkId

CONSTRAINT_ERRORS: dict[str, type[Exception]] = {
    "fk_survey_links_assigned_subject_same_project": SubjectNotFoundError,
}


def listed(project_id: Any = SurveyLink.project_id, subject_id: Any = SurveyLink.assigned_subject_id):
    """The link and its assigned subject's email and account. The subject is
    found by the link's columns, or by the values an insert gives them (an
    INSERT's RETURNING does not correlate subqueries with the new row)."""
    subject = (ProjectSubject.project_id == project_id, ProjectSubject.id == subject_id)
    return (
        SurveyLink,
        select(ProjectSubject.contact_email).where(*subject).scalar_subquery().label("assigned_subject_email"),
        select(ProjectSubject.user_id).where(*subject).scalar_subquery().label("assigned_subject_user_id"),
    )


async def get_intro(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> Row | None:
    """The title and description of the survey's published document, or its
    own title while unpublished; None when there is no such survey. Only the
    two document keys are read, not the whole document."""
    document = type_coerce(SurveyVersion.content, JSONB)
    statement = (
        select(
            func.coalesce(document["title"].astext, Survey.title).label("title"),
            document["description"].astext.label("description"),
        )
        .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
        .where(Survey.project_id == project_id, Survey.id == survey_id)
    )
    return (await session.execute(statement)).one_or_none()


def scoped(project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId):
    return (SurveyLink.project_id == project_id, SurveyLink.survey_id == survey_id, SurveyLink.id == link_id)


async def list_links(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[Row]:
    statement = (
        select(*listed()).where(SurveyLink.project_id == project_id, SurveyLink.survey_id == survey_id).order_by(SurveyLink.created_at, SurveyLink.id)
    )
    return list(await session.execute(statement))


async def get_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> SurveyLink | None:
    return await session.scalar(select(SurveyLink).where(*scoped(project_id, survey_id, link_id)))


async def insert_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: CreateLinkRequest) -> Row:
    statement = (
        insert(SurveyLink)
        .values(project_id=project_id, survey_id=survey_id, **data.model_dump())
        .returning(*listed(project_id, data.assigned_subject_id))
    )
    with constraint_errors(CONSTRAINT_ERRORS):
        return (await session.execute(statement)).one()


async def update_link(
    session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, columns: dict[str, Any]
) -> Row | None:
    """The link as changed; None when the survey has no such link."""
    scope = scoped(project_id, survey_id, link_id)
    if "assigned_subject_id" in columns:
        link = await session.scalar(select(SurveyLink).where(*scope).with_for_update())
        if link is None:
            return None
        if link.assigned_subject_id != columns["assigned_subject_id"] and (
            link.completion_count or await session.scalar(select(SubmissionSession.id).where(SubmissionSession.link_id == link_id).limit(1))
        ):
            raise LinkInUseError
    with constraint_errors(CONSTRAINT_ERRORS):
        return (
            await session.execute(update(SurveyLink).where(*scope).values(columns).returning(*listed()).execution_options(populate_existing=True))
        ).one_or_none()


async def mark_emailed(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> Row | None:
    """The link, emailed now; None when the survey has no such link."""
    return (
        await session.execute(
            update(SurveyLink)
            .where(*scoped(project_id, survey_id, link_id))
            .values(emailed_at=func.now())
            .returning(*listed())
            .execution_options(populate_existing=True)
        )
    ).one_or_none()


async def delete_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> bool:
    """Whether the survey had the link."""
    with constraint_errors({"fk_submission_sessions_link_same_survey": LinkInUseError}):
        return await session.scalar(delete(SurveyLink).where(*scoped(project_id, survey_id, link_id)).returning(SurveyLink.id)) is not None
