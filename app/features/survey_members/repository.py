"""Survey role assignment queries, each scoped to the survey's project."""

from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy import Select, delete, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.features.survey_members.errors import MemberNotFoundError, SurveyNotFoundError, SurveyRoleNotFoundError
from app.features.survey_members.schemas import SurveyMemberRead
from app.models.orm import ProjectMembership, Survey, SurveyMembershipRole, User
from app.models.schema.types import MembershipId, ProjectId, SurveyId, SurveyRoleId


def assignments(project_id: ProjectId, survey_id: SurveyId) -> Select:
    """The survey's role assignments with the columns of ``SurveyMemberRead``."""
    return (
        select(
            SurveyMembershipRole.membership_id,
            ProjectMembership.user_id,
            User.email,
            User.display_name,
            SurveyMembershipRole.role_id,
            SurveyMembershipRole.created_at.label("assigned_at"),
        )
        .join(ProjectMembership, ProjectMembership.id == SurveyMembershipRole.membership_id)
        .join(User, User.id == ProjectMembership.user_id)
        .where(SurveyMembershipRole.project_id == project_id, SurveyMembershipRole.survey_id == survey_id)
    )


async def list_assignments(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[SurveyMemberRead]:
    rows = await session.execute(assignments(project_id, survey_id).order_by(SurveyMembershipRole.created_at, SurveyMembershipRole.membership_id))
    return [SurveyMemberRead.model_validate(row._mapping) for row in rows]


async def get_assignment(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> SurveyMemberRead:
    row = (await session.execute(assignments(project_id, survey_id).where(SurveyMembershipRole.membership_id == membership_id))).one()
    return SurveyMemberRead.model_validate(row._mapping)


async def survey_exists(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> bool:
    return bool(await session.scalar(select(exists().where(Survey.project_id == project_id, Survey.id == survey_id))))


# The assignment's composite foreign keys keep its survey, membership and role in
# its project; the one an insert violates names what the project lacks.
MISSING_REFERENCE: dict[str, type[NotFoundError]] = {
    "fk_survey_membership_roles_survey_same_project": SurveyNotFoundError,
    "fk_survey_membership_roles_membership_same_project": MemberNotFoundError,
    "fk_survey_membership_roles_role_same_project": SurveyRoleNotFoundError,
}


def missing_reference(error: IntegrityError) -> type[NotFoundError] | None:
    cause = error.orig.__cause__ if error.orig is not None else None
    if isinstance(cause, ForeignKeyViolationError):
        return MISSING_REFERENCE.get(cause.as_dict().get("constraint_name", ""))
    return None


async def set_role(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId, role_id: SurveyRoleId) -> None:
    """Assign the role, or replace the one the member held on the survey."""
    statement = insert(SurveyMembershipRole).values(project_id=project_id, survey_id=survey_id, membership_id=membership_id, role_id=role_id)
    try:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[SurveyMembershipRole.survey_id, SurveyMembershipRole.membership_id],
                set_={"role_id": statement.excluded.role_id},
            )
        )
    except IntegrityError as error:
        missing = missing_reference(error)
        if missing is None:
            raise
        raise missing from error


async def remove_role(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> bool:
    """Whether the member had a role on the survey."""
    removed = await session.scalar(
        delete(SurveyMembershipRole)
        .where(
            SurveyMembershipRole.project_id == project_id,
            SurveyMembershipRole.survey_id == survey_id,
            SurveyMembershipRole.membership_id == membership_id,
        )
        .returning(SurveyMembershipRole.membership_id)
    )
    return removed is not None
