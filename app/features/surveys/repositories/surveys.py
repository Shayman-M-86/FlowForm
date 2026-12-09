"""Survey queries, each scoped to the survey's project."""

from collections.abc import Sequence

from sqlalchemy import ColumnElement, Row, delete, insert, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.integrity import blocked_by
from app.features.surveys.errors import SurveyHasSubmissionsError, SurveySlugConflictError
from app.features.surveys.schemas import CreateSurveyRequest
from app.models.orm import (
    Permission,
    ProjectMembership,
    ResponseStore,
    SubmissionSession,
    Survey,
    SurveyMembershipRole,
    SurveyVersion,
    project_role_permissions,
    survey_role_permissions,
)
from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, SurveyId, UserId

# Each read gives the survey with the number of its published version.
published_version_number = (
    select(SurveyVersion.version_number).where(SurveyVersion.id == Survey.published_version_id).scalar_subquery().label("published_version_number")
)


async def list_surveys(session: AsyncSession, project_id: ProjectId) -> Sequence[Row]:
    return (
        await session.execute(
            select(Survey, published_version_number).where(Survey.project_id == project_id).order_by(Survey.created_at.desc(), Survey.id.desc())
        )
    ).all()


async def get_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> Row | None:
    return (
        await session.execute(select(Survey, published_version_number).where(Survey.project_id == project_id, Survey.id == survey_id))
    ).one_or_none()


async def create_survey(session: AsyncSession, user_id: UserId, project_id: ProjectId, data: CreateSurveyRequest) -> Row:
    """Responses go to the project's platform store, which every project is created with.
    The public slug is the only unique value, so an integrity violation is a slug conflict."""
    platform_store = (
        select(ResponseStore.id)
        .where(ResponseStore.project_id == project_id, ResponseStore.store_type == "platform_postgres", ResponseStore.is_active)
        .order_by(ResponseStore.id)
        .limit(1)
        .scalar_subquery()
    )
    try:
        return (
            await session.execute(
                insert(Survey)
                .values(
                    project_id=project_id,
                    title=data.title,
                    visibility=data.visibility,
                    public_slug=data.public_slug,
                    default_response_store_id=platform_store,
                    created_by_user_id=user_id,
                )
                # A new survey has no published version.
                .returning(Survey, literal(None).label("published_version_number"))
            )
        ).one()
    except IntegrityError as error:
        raise SurveySlugConflictError from error


async def update_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, columns: dict[str, object]) -> Row | None:
    """The survey as changed; None when the project has no such survey. The
    public slug is the only unique value, so an integrity violation is a slug conflict."""
    try:
        return (
            await session.execute(
                update(Survey)
                .where(Survey.project_id == project_id, Survey.id == survey_id)
                .values(columns)
                .returning(Survey, published_version_number)
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
    except IntegrityError as error:
        raise SurveySlugConflictError from error


async def delete_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> bool:
    """Whether the project had the survey. Its submission sessions refuse the
    delete (RESTRICT), and so does one being created concurrently: its insert
    holds a key-share lock on the survey, so the delete waits and then sees it."""
    try:
        deleted = await session.scalar(delete(Survey).where(Survey.project_id == project_id, Survey.id == survey_id).returning(Survey.id))
    except IntegrityError as error:
        if blocked_by(error, SubmissionSession.__tablename__):
            raise SurveyHasSubmissionsError from error
        raise
    return deleted is not None


def granted_by_project_role() -> ColumnElement[bool]:
    return Permission.id.in_(select(project_role_permissions.c.permission_id).where(project_role_permissions.c.role_id == ProjectMembership.role_id))


def granted_by_survey_role(survey_id: SurveyId) -> ColumnElement[bool]:
    return Permission.id.in_(
        select(survey_role_permissions.c.permission_id)
        .join(SurveyMembershipRole, SurveyMembershipRole.role_id == survey_role_permissions.c.role_id)
        .where(SurveyMembershipRole.membership_id == ProjectMembership.id, SurveyMembershipRole.survey_id == survey_id)
    )


async def get_survey_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId, survey_id: SurveyId) -> list[PermissionName]:
    """The permissions the user's active membership grants on the survey: those
    of its project role and of its role on the survey (read directly, not
    through a cached grant). None when the survey is not in the project."""
    statement = (
        select(Permission.name)
        .select_from(ProjectMembership)
        .where(ProjectMembership.user_id == user_id, ProjectMembership.project_id == project_id, ProjectMembership.status == "active")
        .join(Survey, (Survey.project_id == ProjectMembership.project_id) & (Survey.id == survey_id))
        .join(Permission, or_(granted_by_project_role(), granted_by_survey_role(survey_id)))
        .order_by(Permission.name)
    )
    return list(await session.scalars(statement))
