"""Permission queries against the core database."""

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.guards.permissions.tokens import Grant
from app.models.orm import (
    Permission,
    ProjectMembership,
    Survey,
    SurveyMembershipRole,
    User,
    project_role_permissions,
    survey_role_permissions,
)
from app.models.schema.types import Auth0UserId, DatabaseId


def granted(project_id: DatabaseId, survey_id: DatabaseId | None) -> ColumnElement[bool]:
    """The membership's project role grants the permission, or, for a survey,
    its role on that survey does."""
    by_project_role = Permission.id.in_(
        select(project_role_permissions.c.permission_id).where(project_role_permissions.c.role_id == ProjectMembership.role_id)
    )
    if survey_id is None:
        return by_project_role
    by_survey_role = Permission.id.in_(
        select(survey_role_permissions.c.permission_id)
        .join(
            SurveyMembershipRole,
            SurveyMembershipRole.role_id == survey_role_permissions.c.role_id,
        )
        .where(
            SurveyMembershipRole.membership_id == ProjectMembership.id,
            SurveyMembershipRole.project_id == project_id,
            SurveyMembershipRole.survey_id == survey_id,
        )
    )
    return or_(by_project_role, by_survey_role)


async def get_grant(
    session: AsyncSession,
    auth0_user_id: Auth0UserId,
    project_id: DatabaseId,
    survey_id: DatabaseId | None = None,
) -> Grant | None:
    statement = (
        select(User.id.label("user_id"), Permission.name)
        .join(User.project_memberships)
        .where(
            User.auth0_user_id == auth0_user_id,
            ProjectMembership.project_id == project_id,
            ProjectMembership.status == "active",
        )
    )

    if survey_id is not None:
        statement = statement.join(
            Survey,
            (Survey.id == survey_id) & (Survey.project_id == ProjectMembership.project_id),
        )

    rows = (await session.execute(statement.join(Permission, granted(project_id, survey_id)))).all()
    if not rows:
        return None

    return Grant(
        sub=auth0_user_id,
        user_id=rows[0].user_id,
        project_id=project_id,
        survey_id=survey_id,
        permissions=frozenset(row.name for row in rows),
    )
