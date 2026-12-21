"""Survey link queries, each scoped to the link's survey and project. Link queries return the link with its assigned
subject's reachability. A link's url is built from ``get_link`` and ``get_intro``."""

from typing import Any

from sqlalchemy import Row, bindparam, delete, func, insert, select, type_coerce, update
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


LISTED = listed()

# One link of the survey. Its update statements write survey_links, whose
# ``project_id`` and ``survey_id`` columns reserve those parameter names.
SCOPE = (
    SurveyLink.project_id == bindparam("where_project_id"),
    SurveyLink.survey_id == bindparam("where_survey_id"),
    SurveyLink.id == bindparam("link_id"),
)


def scope(project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> dict[str, Any]:
    return {"where_project_id": project_id, "where_survey_id": survey_id, "link_id": link_id}


DOCUMENT = type_coerce(SurveyVersion.content, JSONB)
_GET_INTRO = (
    select(
        func.coalesce(DOCUMENT["title"].astext, Survey.title).label("title"),
        DOCUMENT["description"].astext.label("description"),
    )
    .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
    .where(Survey.project_id == bindparam("project_id"), Survey.id == bindparam("survey_id"))
)


async def get_intro(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> Row | None:
    """The title and description of the survey's published document, or its
    own title while unpublished; None when there is no such survey. Only the
    two document keys are read, not the whole document."""
    return (await session.execute(_GET_INTRO, {"project_id": project_id, "survey_id": survey_id})).one_or_none()


_LIST_LINKS = (
    select(*LISTED)
    .where(SurveyLink.project_id == bindparam("project_id"), SurveyLink.survey_id == bindparam("survey_id"))
    .order_by(SurveyLink.created_at, SurveyLink.id)
)


async def list_links(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[Row]:
    return list(await session.execute(_LIST_LINKS, {"project_id": project_id, "survey_id": survey_id}))


_GET_LINK = select(SurveyLink).where(*SCOPE)


async def get_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> SurveyLink | None:
    return await session.scalar(_GET_LINK, scope(project_id, survey_id, link_id))


# Every field of the request is a column of the link.
_INSERT_LINK = (
    insert(SurveyLink)
    .values(
        project_id=bindparam("project_id"), survey_id=bindparam("survey_id"), **{field: bindparam(field) for field in CreateLinkRequest.model_fields}
    )
    .returning(*listed(bindparam("project_id"), bindparam("assigned_subject_id")))
    .execution_options(dml_strategy="orm")
)


async def insert_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: CreateLinkRequest) -> Row:
    with constraint_errors(CONSTRAINT_ERRORS):
        return (await session.execute(_INSERT_LINK, {"project_id": project_id, "survey_id": survey_id, **data.model_dump()})).one()


_LOCK_LINK = select(SurveyLink).where(*SCOPE).with_for_update()
_LINK_HAS_SESSIONS = select(SubmissionSession.id).where(SubmissionSession.link_id == bindparam("link_id")).limit(1)
# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
_UPDATE_LINK = update(SurveyLink).where(*SCOPE).returning(*LISTED).execution_options(populate_existing=True, synchronize_session=False)


async def update_link(
    session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, columns: dict[str, Any]
) -> Row | None:
    """The link as changed; None when the survey has no such link."""
    parameters = scope(project_id, survey_id, link_id)
    if "assigned_subject_id" in columns:
        link = await session.scalar(_LOCK_LINK, parameters)
        if link is None:
            return None
        if link.assigned_subject_id != columns["assigned_subject_id"] and (
            link.completion_count or await session.scalar(_LINK_HAS_SESSIONS, {"link_id": link_id})
        ):
            raise LinkInUseError
    with constraint_errors(CONSTRAINT_ERRORS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        return (await session.execute(_UPDATE_LINK.values(columns), parameters)).one_or_none()


_MARK_EMAILED = (
    update(SurveyLink)
    .where(*SCOPE)
    .values(emailed_at=func.now())
    .returning(*LISTED)
    .execution_options(populate_existing=True, synchronize_session=False)
)


async def mark_emailed(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> Row | None:
    """The link, emailed now; None when the survey has no such link."""
    return (await session.execute(_MARK_EMAILED, scope(project_id, survey_id, link_id))).one_or_none()


_DELETE_LINK = delete(SurveyLink).where(*SCOPE).returning(SurveyLink.id).execution_options(synchronize_session=False)


async def delete_link(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> bool:
    """Whether the survey had the link."""
    with constraint_errors({"fk_submission_sessions_link_same_survey": LinkInUseError}):
        return await session.scalar(_DELETE_LINK, scope(project_id, survey_id, link_id)) is not None
