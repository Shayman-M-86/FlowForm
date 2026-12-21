"""Project membership queries and members' survey role assignments, each
scoped to the project."""

from sqlalchemy import bindparam, delete, exists, false, func, select, update
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.database.integrity import constraint_errors
from app.features.projects.errors import MemberNotFoundError, ProjectRoleNotFoundError, SurveyNotFoundError, SurveyRoleNotFoundError
from app.features.projects.schemas import MemberResponse, SurveyMemberResponse, UpdateMemberRequest
from app.models.orm import ProjectMembership, ProjectRole, Survey, SurveyMembershipRole, User
from app.models.schema.responses import from_row
from app.models.schema.types import MembershipId, ProjectId, SurveyId, SurveyRoleId

MEMBER_CONSTRAINTS = {"fk_project_memberships_role_same_project": ProjectRoleNotFoundError}

# The assignment's composite foreign keys keep its survey, membership and role in
# its project; the one an insert violates names what the project lacks.
MISSING_REFERENCE: dict[str, type[NotFoundError]] = {
    "fk_survey_membership_roles_survey_same_project": SurveyNotFoundError,
    "fk_survey_membership_roles_membership_same_project": MemberNotFoundError,
    "fk_survey_membership_roles_role_same_project": SurveyRoleNotFoundError,
}

# The project's memberships with the columns of ``MemberResponse``.
MEMBERS = (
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
    .where(ProjectMembership.project_id == bindparam("project_id"))
)

_LIST_MEMBERS = MEMBERS.order_by(ProjectMembership.created_at, ProjectMembership.id)


async def list_members(session: AsyncSession, project_id: ProjectId) -> list[MemberResponse]:
    rows = await session.execute(_LIST_MEMBERS, {"project_id": project_id})
    return [from_row(MemberResponse, row) for row in rows]


_GET_MEMBER = MEMBERS.where(ProjectMembership.id == bindparam("membership_id"))


async def get_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId) -> MemberResponse | None:
    """The membership, or None when the project has no such membership."""
    row = (await session.execute(_GET_MEMBER, {"project_id": project_id, "membership_id": membership_id})).one_or_none()
    return None if row is None else from_row(MemberResponse, row)


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
# ``project_id`` names a project_memberships column, so the project is ``where_project_id``.
_UPDATE_MEMBER = (
    update(ProjectMembership)
    .where(ProjectMembership.project_id == bindparam("where_project_id"), ProjectMembership.id == bindparam("membership_id"))
    .execution_options(synchronize_session=False)
)


async def update_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId, data: UpdateMemberRequest) -> None:
    """The membership's foreign key holds a new role until commit; one deleted
    since it was read is not found."""
    with constraint_errors(MEMBER_CONSTRAINTS):
        await session.execute(
            # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
            _UPDATE_MEMBER.values(data.model_dump(exclude_unset=True)),
            {"where_project_id": project_id, "membership_id": membership_id},
        )


_DELETE_MEMBER = (
    delete(ProjectMembership)
    .where(ProjectMembership.project_id == bindparam("project_id"), ProjectMembership.id == bindparam("membership_id"))
    .returning(ProjectMembership.id)
    .execution_options(synchronize_session=False)
)


async def delete_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId) -> bool:
    """Whether the project had the membership. The member's survey roles go with it."""
    deleted = await session.scalar(_DELETE_MEMBER, {"project_id": project_id, "membership_id": membership_id})
    return deleted is not None


# ── Survey role assignments ───────────────────────────────────────────────────

# The survey's role assignments with the columns of ``SurveyMemberResponse``.
ASSIGNMENTS = (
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
    .where(SurveyMembershipRole.project_id == bindparam("project_id"), SurveyMembershipRole.survey_id == bindparam("survey_id"))
)

_LIST_ASSIGNMENTS = ASSIGNMENTS.order_by(SurveyMembershipRole.created_at, SurveyMembershipRole.membership_id)


async def list_assignments(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[SurveyMemberResponse]:
    rows = await session.execute(_LIST_ASSIGNMENTS, {"project_id": project_id, "survey_id": survey_id})
    return [from_row(SurveyMemberResponse, row) for row in rows]


_GET_ASSIGNMENT = ASSIGNMENTS.where(SurveyMembershipRole.membership_id == bindparam("membership_id"))


async def get_assignment(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> SurveyMemberResponse:
    row = (await session.execute(_GET_ASSIGNMENT, {"project_id": project_id, "survey_id": survey_id, "membership_id": membership_id})).one()
    return from_row(SurveyMemberResponse, row)


_SURVEY_EXISTS = select(exists().where(Survey.project_id == bindparam("project_id"), Survey.id == bindparam("survey_id")))


async def survey_exists(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> bool:
    return bool(await session.scalar(_SURVEY_EXISTS, {"project_id": project_id, "survey_id": survey_id}))


def set_role_statement() -> Insert:
    """The upsert's conflict clause refers to the insert it extends."""
    statement = insert(SurveyMembershipRole).values(
        project_id=bindparam("project_id"),
        survey_id=bindparam("survey_id"),
        membership_id=bindparam("membership_id"),
        role_id=bindparam("role_id"),
    )
    return statement.on_conflict_do_update(
        index_elements=[SurveyMembershipRole.survey_id, SurveyMembershipRole.membership_id],
        set_={"role_id": statement.excluded.role_id},
    ).execution_options(dml_strategy="orm")


_SET_ROLE = set_role_statement()


async def set_role(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId, role_id: SurveyRoleId) -> None:
    """Assign the role, or replace the one the member held on the survey."""
    with constraint_errors(MISSING_REFERENCE):
        await session.execute(_SET_ROLE, {"project_id": project_id, "survey_id": survey_id, "membership_id": membership_id, "role_id": role_id})


_REMOVE_ROLE = (
    delete(SurveyMembershipRole)
    .where(
        SurveyMembershipRole.project_id == bindparam("project_id"),
        SurveyMembershipRole.survey_id == bindparam("survey_id"),
        SurveyMembershipRole.membership_id == bindparam("membership_id"),
    )
    .returning(SurveyMembershipRole.membership_id)
    .execution_options(synchronize_session=False)
)


async def remove_role(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> bool:
    """Whether the member had a role on the survey."""
    removed = await session.scalar(_REMOVE_ROLE, {"project_id": project_id, "survey_id": survey_id, "membership_id": membership_id})
    return removed is not None
