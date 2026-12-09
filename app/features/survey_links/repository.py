"""Survey link queries, each scoped to the link's survey and project. Every
query is one statement. Link queries return the link with its assigned
subject's reachability; writes also return the survey's visibility, which the
link rules read. A link's url is built from ``get_link`` and ``get_intro``."""

from typing import Any

from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy import Row, delete, func, insert, select, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.survey_links.errors import LinkTokenConflictError, SubjectNotFoundError
from app.features.survey_links.schemas import CreateLinkRequest
from app.models.orm import ProjectSubject, Survey, SurveyLink, SurveyVersion
from app.models.schema.types import ProjectId, SurveyId, SurveyLinkId

ASSIGNED_SUBJECT_KEY = "fk_survey_links_assigned_subject_same_project"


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


def returned(project_id: Any = SurveyLink.project_id, survey_id: Any = SurveyLink.survey_id, subject_id: Any = SurveyLink.assigned_subject_id):
    """What ``listed`` gives, and the survey's visibility, for a written link."""
    survey = (Survey.project_id == project_id, Survey.id == survey_id)
    return (*listed(project_id, subject_id), select(Survey.visibility).where(*survey).scalar_subquery().label("survey_visibility"))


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


def translate(error: IntegrityError) -> Exception:
    """An assigned subject outside the project, or a token collision."""
    cause = error.orig.__cause__ if error.orig is not None else None
    if isinstance(cause, ForeignKeyViolationError) and cause.as_dict().get("constraint_name") == ASSIGNED_SUBJECT_KEY:
        return SubjectNotFoundError()
    return LinkTokenConflictError()


async def list_links(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[Row]:
    statement = (
        select(*listed())
        .where(SurveyLink.project_id == project_id, SurveyLink.survey_id == survey_id)
        .order_by(SurveyLink.created_at, SurveyLink.id)
    )
    return list(await session.execute(statement))


async def get_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> SurveyLink | None:
    return await session.scalar(select(SurveyLink).where(*scoped(project_id, survey_id, link_id)))


async def insert_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: CreateLinkRequest, token: str) -> Row:
    statement = (
        insert(SurveyLink)
        .values(project_id=project_id, survey_id=survey_id, token=token, **data.model_dump())
        .returning(*returned(project_id, survey_id, data.assigned_subject_id))
    )
    try:
        return (await session.execute(statement)).one()
    except IntegrityError as error:
        raise translate(error) from error


async def update_link(
    session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, columns: dict[str, Any]
) -> Row | None:
    """The link as changed; None when the survey has no such link."""
    try:
        return (
            await session.execute(
                update(SurveyLink)
                .where(*scoped(project_id, survey_id, link_id))
                .values(columns)
                .returning(*returned())
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
    except IntegrityError as error:
        raise translate(error) from error


async def mark_emailed(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> Row | None:
    """The link, emailed now; None when the survey has no such link."""
    return (
        await session.execute(
            update(SurveyLink)
            .where(*scoped(project_id, survey_id, link_id))
            .values(emailed_at=func.now())
            .returning(*returned())
            .execution_options(populate_existing=True)
        )
    ).one_or_none()


async def delete_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> bool:
    """Whether the survey had the link."""
    return await session.scalar(delete(SurveyLink).where(*scoped(project_id, survey_id, link_id)).returning(SurveyLink.id)) is not None
