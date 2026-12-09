"""Project membership queries and members' survey role assignments, each
scoped to the project."""

from sqlalchemy import Select, delete, exists, false, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.database.integrity import violated_foreign_key
from app.features.projects.errors import MemberNotFoundError, ProjectRoleNotFoundError, SurveyNotFoundError, SurveyRoleNotFoundError
from app.features.projects.schemas import MemberResponse, SurveyMemberResponse, UpdateMemberRequest
from app.models.orm import ProjectMembership, ProjectRole, Survey, SurveyMembershipRole, User
from app.models.schema.responses import from_row
from app.models.schema.types import MembershipId, ProjectId, SurveyId, SurveyRoleId


def members(project_id: ProjectId) -> Select:
    """The project's memberships with the columns of ``MemberResponse``."""
    return (
        select(
            ProjectMembership.id,
            ProjectMembership.user_id,
            User.email,
            User.display_name,
            ProjectMembership.role_id,
            # A member without a role is not the owner.
            func.coalesce(ProjectRole.is_system_role, false()).label("is_owner"),
            ProjectMembership.status,
            ProjectMembership.created_at.label("joined_at"),
        )
        .join(User, User.id == ProjectMembership.user_id)
        .outerjoin(
            ProjectRole,
            (ProjectRole.project_id == ProjectMembership.project_id) & (ProjectRole.id == ProjectMembership.role_id),
        )
        .where(ProjectMembership.project_id == project_id)
    )


async def list_members(session: AsyncSession, project_id: ProjectId) -> list[MemberResponse]:
    rows = await session.execute(members(project_id).order_by(ProjectMembership.created_at, ProjectMembership.id))
    return [from_row(MemberResponse, row) for row in rows]


ROLE_KEY = "fk_project_memberships_role_same_project"


async def get_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId) -> MemberResponse | None:
    """The membership, or None when the project has no such membership."""
    row = (await session.execute(members(project_id).where(ProjectMembership.id == membership_id))).one_or_none()
    return None if row is None else from_row(MemberResponse, row)


async def update_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId, data: UpdateMemberRequest) -> None:
    """The membership's foreign key holds a new role until commit; one deleted
    since it was read is not found."""
    try:
        await session.execute(
            update(ProjectMembership)
            .where(ProjectMembership.project_id == project_id, ProjectMembership.id == membership_id)
            .values(data.model_dump(exclude_unset=True))
        )
    except IntegrityError as error:
        if violated_foreign_key(error) == ROLE_KEY:
            raise ProjectRoleNotFoundError from error
        raise


async def delete_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId) -> bool:
    """Whether the project had the membership. The member's survey roles go with it."""
    deleted = await session.scalar(
        delete(ProjectMembership)
        .where(ProjectMembership.project_id == project_id, ProjectMembership.id == membership_id)
        .returning(ProjectMembership.id)
    )
    return deleted is not None


# ── Survey role assignments ───────────────────────────────────────────────────


def assignments(project_id: ProjectId, survey_id: SurveyId) -> Select:
    """The survey's role assignments with the columns of ``SurveyMemberResponse``."""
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


async def list_assignments(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[SurveyMemberResponse]:
    rows = await session.execute(assignments(project_id, survey_id).order_by(SurveyMembershipRole.created_at, SurveyMembershipRole.membership_id))
    return [from_row(SurveyMemberResponse, row) for row in rows]


async def get_assignment(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> SurveyMemberResponse:
    row = (await session.execute(assignments(project_id, survey_id).where(SurveyMembershipRole.membership_id == membership_id))).one()
    return from_row(SurveyMemberResponse, row)


async def survey_exists(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> bool:
    return bool(await session.scalar(select(exists().where(Survey.project_id == project_id, Survey.id == survey_id))))


# The assignment's composite foreign keys keep its survey, membership and role in
# its project; the one an insert violates names what the project lacks.
MISSING_REFERENCE: dict[str, type[NotFoundError]] = {
    "fk_survey_membership_roles_survey_same_project": SurveyNotFoundError,
    "fk_survey_membership_roles_membership_same_project": MemberNotFoundError,
    "fk_survey_membership_roles_role_same_project": SurveyRoleNotFoundError,
}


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
        missing = MISSING_REFERENCE.get(violated_foreign_key(error) or "")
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
