"""Permission queries against the core database."""

from sqlalchemy import bindparam, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.guards.permissions.tokens import Grant
from app.models.orm import (
    Permission,
    ProjectMembership,
    Survey,
    SurveyMembershipRole,
    project_role_permissions,
    survey_role_permissions,
)
from app.models.schema.types import DatabaseId, UserId

# The membership's project role grants the permission, or, for a survey, its role on that survey does.
GRANTED_BY_PROJECT_ROLE = Permission.id.in_(
    select(project_role_permissions.c.permission_id).where(project_role_permissions.c.role_id == ProjectMembership.role_id)
)
GRANTED_BY_SURVEY_ROLE = Permission.id.in_(
    select(survey_role_permissions.c.permission_id)
    .join(
        SurveyMembershipRole,
        SurveyMembershipRole.role_id == survey_role_permissions.c.role_id,
    )
    .where(
        SurveyMembershipRole.membership_id == ProjectMembership.id,
        SurveyMembershipRole.project_id == bindparam("project_id"),
        SurveyMembershipRole.survey_id == bindparam("survey_id"),
    )
)

ACTIVE_MEMBERSHIP = (
    select(Permission.name)
    .select_from(ProjectMembership)
    .where(
        ProjectMembership.user_id == bindparam("user_id"),
        ProjectMembership.project_id == bindparam("project_id"),
        ProjectMembership.status == "active",
    )
)

_GET_PROJECT_GRANT = ACTIVE_MEMBERSHIP.join(Permission, GRANTED_BY_PROJECT_ROLE)
_GET_SURVEY_GRANT = ACTIVE_MEMBERSHIP.join(
    Survey,
    (Survey.id == bindparam("survey_id")) & (Survey.project_id == ProjectMembership.project_id),
).join(Permission, or_(GRANTED_BY_PROJECT_ROLE, GRANTED_BY_SURVEY_ROLE))


async def get_grant(
    session: AsyncSession,
    user_id: UserId,
    project_id: DatabaseId,
    survey_id: DatabaseId | None = None,
) -> Grant | None:
    statement = _GET_PROJECT_GRANT if survey_id is None else _GET_SURVEY_GRANT
    rows = (await session.execute(statement, {"user_id": user_id, "project_id": project_id, "survey_id": survey_id})).all()
    if not rows:
        return None

    return Grant(
        user_id=user_id,
        project_id=project_id,
        survey_id=survey_id,
        permissions=frozenset(row.name for row in rows),
    )
