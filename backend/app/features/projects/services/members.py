"""Project member workflows, and members' roles on individual surveys.

Members cannot change or remove their own membership, the owner's membership is
protected, and the Owner role is never assigned. What the rules read is not
locked: a membership's user never changes, and neither does whether it is the
owner's, since the Owner role is never assigned and the owner's role never
changed. The writes find a membership deleted since.

Setting a member's role on a survey assigns it, or replaces the one the member
held there. The survey, member and role must all belong to the project: the
assignment's composite foreign keys check that, and hold it against concurrent
deletes."""

from asyncpg import Connection

from app.features.projects.errors import (
    MemberNotFoundError,
    MemberSelfActionError,
    OwnerProtectedError,
    ProjectRoleNotFoundError,
    SurveyMemberNotFoundError,
    SurveyNotFoundError,
)
from app.features.projects.repositories import members as repository
from app.features.projects.repositories import roles
from app.features.projects.schemas import MemberResponse, SetSurveyRoleRequest, SurveyAssignmentResponse, SurveyMemberResponse, UpdateMemberRequest
from app.helpers import require
from app.models.schema.types import MembershipId, ProjectId, SurveyId, UserId


async def get_other_member(conn: Connection, user_id: UserId, project_id: ProjectId, membership_id: MembershipId) -> MemberResponse:
    """A membership that is not the acting user's own."""
    member = require(await repository.get_member(conn, project_id, membership_id), MemberNotFoundError)
    if member.user_id == user_id:
        raise MemberSelfActionError
    return member


async def check_changes(conn: Connection, project_id: ProjectId, member: MemberResponse, data: UpdateMemberRequest) -> None:
    """The owner keeps their role and stays active. A new role must be a
    non-system role of the project."""
    if member.is_owner and ("role_id" in data.model_fields_set or data.status == "suspended"):
        raise OwnerProtectedError
    if data.role_id is None:
        return
    if require(await roles.is_system_role(conn, project_id, data.role_id), ProjectRoleNotFoundError):
        raise OwnerProtectedError


async def list_members(conn: Connection, project_id: ProjectId) -> list[MemberResponse]:
    return await repository.list_members(conn, project_id)


async def update_member(
    conn: Connection,
    user_id: UserId,
    project_id: ProjectId,
    membership_id: MembershipId,
    data: UpdateMemberRequest,
) -> MemberResponse:
    """The membership is read back after the update; it is not found if it was
    deleted meanwhile."""
    async with conn.transaction():
        member = await get_other_member(conn, user_id, project_id, membership_id)
        await check_changes(conn, project_id, member, data)
        await repository.update_member(conn, project_id, membership_id, data)
        return require(await repository.get_member(conn, project_id, membership_id), MemberNotFoundError)


async def remove_member(conn: Connection, user_id: UserId, project_id: ProjectId, membership_id: MembershipId) -> None:
    async with conn.transaction():
        member = await get_other_member(conn, user_id, project_id, membership_id)
        if member.is_owner:
            raise OwnerProtectedError
        if not await repository.delete_member(conn, project_id, membership_id):
            raise MemberNotFoundError


async def list_survey_members(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> list[SurveyMemberResponse]:
    """Assignments exist only on a survey of the project, so the survey is
    looked up only when it has none."""
    members = await repository.list_assignments(conn, project_id, survey_id)
    if not members and not await repository.survey_exists(conn, project_id, survey_id):
        raise SurveyNotFoundError
    return members


async def set_survey_role(
    conn: Connection, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId, data: SetSurveyRoleRequest
) -> SurveyMemberResponse:
    async with conn.transaction():
        await repository.set_role(conn, project_id, survey_id, membership_id, data.role_id)
        return await repository.get_assignment(conn, project_id, survey_id, membership_id)


async def remove_survey_role(conn: Connection, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> None:
    async with conn.transaction():
        if not await repository.remove_role(conn, project_id, survey_id, membership_id):
            raise SurveyMemberNotFoundError


async def list_project_assignments(conn: Connection, project_id: ProjectId) -> list[SurveyAssignmentResponse]:
    return await repository.list_project_assignments(conn, project_id)
