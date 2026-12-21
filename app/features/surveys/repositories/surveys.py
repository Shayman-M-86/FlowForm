"""Survey queries, each scoped to the survey's project."""

from collections.abc import Sequence

from sqlalchemy import Row, bindparam, delete, insert, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.integrity import constraint_errors
from app.features.surveys.errors import SurveyHasSubmissionsError, SurveySlugConflictError, SurveyVisibilitySlugError
from app.features.surveys.schemas import CreateSurveyRequest
from app.models.orm import (
    Permission,
    ProjectMembership,
    ResponseStore,
    Survey,
    SurveyMembershipRole,
    SurveyVersion,
    project_role_permissions,
    survey_role_permissions,
)
from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, SurveyId, UserId

SURVEY_CONSTRAINTS = {
    "ck_surveys_visibility": SurveyVisibilitySlugError,
    "uq_surveys_public_slug": SurveySlugConflictError,
    "fk_submission_sessions_survey_same_project": SurveyHasSubmissionsError,
    "fk_submission_sessions_version_same_survey": SurveyHasSubmissionsError,
    "fk_submission_sessions_key_version_same_survey": SurveyHasSubmissionsError,
}

# Each read gives the survey with the number of its published version.
published_version_number = (
    select(SurveyVersion.version_number).where(SurveyVersion.id == Survey.published_version_id).scalar_subquery().label("published_version_number")
)

_LIST_SURVEYS = (
    select(Survey, published_version_number).where(Survey.project_id == bindparam("project_id")).order_by(Survey.created_at.desc(), Survey.id.desc())
)


async def list_surveys(session: AsyncSession, project_id: ProjectId) -> Sequence[Row]:
    return (await session.execute(_LIST_SURVEYS, {"project_id": project_id})).all()


_GET_SURVEY = select(Survey, published_version_number).where(Survey.project_id == bindparam("project_id"), Survey.id == bindparam("survey_id"))


async def get_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> Row | None:
    return (await session.execute(_GET_SURVEY, {"project_id": project_id, "survey_id": survey_id})).one_or_none()


# Responses go to the project's platform store, which every project is created with.
PLATFORM_STORE = (
    select(ResponseStore.id)
    .where(ResponseStore.project_id == bindparam("project_id"), ResponseStore.store_type == "platform_postgres", ResponseStore.is_active)
    .order_by(ResponseStore.id)
    .limit(1)
    .scalar_subquery()
)
_CREATE_SURVEY = (
    insert(Survey)
    .values(
        project_id=bindparam("project_id"),
        title=bindparam("title"),
        visibility=bindparam("visibility"),
        public_slug=bindparam("public_slug"),
        default_response_store_id=PLATFORM_STORE,
        created_by_user_id=bindparam("user_id"),
    )
    # A new survey has no published version.
    .returning(Survey, literal(None).label("published_version_number"))
    .execution_options(dml_strategy="orm")
)


async def create_survey(session: AsyncSession, user_id: UserId, project_id: ProjectId, data: CreateSurveyRequest) -> Row:
    parameters = {"project_id": project_id, "title": data.title, "visibility": data.visibility, "public_slug": data.public_slug, "user_id": user_id}
    with constraint_errors(SURVEY_CONSTRAINTS):
        return (await session.execute(_CREATE_SURVEY, parameters)).one()


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
# ``project_id`` names a surveys column, so the project is ``where_project_id``.
_UPDATE_SURVEY = (
    update(Survey)
    .where(Survey.project_id == bindparam("where_project_id"), Survey.id == bindparam("survey_id"))
    .returning(Survey, published_version_number)
    .execution_options(populate_existing=True, synchronize_session=False)
)


async def update_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, columns: dict[str, object]) -> Row | None:
    """The survey as changed; None when the project has no such survey."""
    with constraint_errors(SURVEY_CONSTRAINTS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        return (await session.execute(_UPDATE_SURVEY.values(columns), {"where_project_id": project_id, "survey_id": survey_id})).one_or_none()


_DELETE_SURVEY = (
    delete(Survey)
    .where(Survey.project_id == bindparam("project_id"), Survey.id == bindparam("survey_id"))
    .returning(Survey.id)
    .execution_options(synchronize_session=False)
)


async def delete_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> bool:
    """Whether the project had the survey. Its submission sessions refuse the
    delete (RESTRICT), and so does one being created concurrently: its insert
    holds a key-share lock on the survey, so the delete waits and then sees it."""
    with constraint_errors(SURVEY_CONSTRAINTS):
        deleted = await session.scalar(_DELETE_SURVEY, {"project_id": project_id, "survey_id": survey_id})
    return deleted is not None


GRANTED_BY_PROJECT_ROLE = Permission.id.in_(
    select(project_role_permissions.c.permission_id).where(project_role_permissions.c.role_id == ProjectMembership.role_id)
)
GRANTED_BY_SURVEY_ROLE = Permission.id.in_(
    select(survey_role_permissions.c.permission_id)
    .join(SurveyMembershipRole, SurveyMembershipRole.role_id == survey_role_permissions.c.role_id)
    .where(SurveyMembershipRole.membership_id == ProjectMembership.id, SurveyMembershipRole.survey_id == bindparam("survey_id"))
)
_GET_SURVEY_PERMISSIONS = (
    select(Permission.name)
    .select_from(ProjectMembership)
    .where(
        ProjectMembership.user_id == bindparam("user_id"),
        ProjectMembership.project_id == bindparam("project_id"),
        ProjectMembership.status == "active",
    )
    .join(Survey, (Survey.project_id == ProjectMembership.project_id) & (Survey.id == bindparam("survey_id")))
    .join(Permission, or_(GRANTED_BY_PROJECT_ROLE, GRANTED_BY_SURVEY_ROLE))
    .order_by(Permission.name)
)


async def get_survey_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId, survey_id: SurveyId) -> list[PermissionName]:
    """The permissions the user's active membership grants on the survey: those
    of its project role and of its role on the survey (read directly, not
    through a cached grant). None when the survey is not in the project."""
    return list(await session.scalars(_GET_SURVEY_PERMISSIONS, {"user_id": user_id, "project_id": project_id, "survey_id": survey_id}))
