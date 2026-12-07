"""Project member workflows. Members cannot change or remove their own
membership, the owner's membership is protected, and the Owner role is never
assigned.

What the rules read is not locked: a membership's user never changes, and
neither does whether it is the owner's, since the Owner role is never assigned
and the owner's role never changed. The writes find a membership deleted since."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.project_members import repository
from app.features.project_members.errors import MemberNotFoundError, MemberRoleNotFoundError, MemberSelfActionError, OwnerProtectedError
from app.features.project_members.schemas import MemberRead, UpdateMemberRequest
from app.models.schema.types import MembershipId, ProjectId, UserId


def found(member: MemberRead | None) -> MemberRead:
    if member is None:
        raise MemberNotFoundError
    return member


async def get_other_member(session: AsyncSession, user_id: UserId, project_id: ProjectId, membership_id: MembershipId) -> MemberRead:
    """A membership that is not the acting user's own."""
    member = found(await repository.get_member(session, project_id, membership_id))
    if member.user_id == user_id:
        raise MemberSelfActionError
    return member


async def check_changes(session: AsyncSession, project_id: ProjectId, member: MemberRead, data: UpdateMemberRequest) -> None:
    """The owner keeps their role and stays active. A new role must be a
    non-system role of the project."""
    if member.is_owner and ("role_id" in data.model_fields_set or data.status == "suspended"):
        raise OwnerProtectedError
    if data.role_id is None:
        return
    is_system_role = await repository.is_system_role(session, project_id, data.role_id)
    if is_system_role is None:
        raise MemberRoleNotFoundError
    if is_system_role:
        raise OwnerProtectedError


async def list_members(session: AsyncSession, project_id: ProjectId) -> list[MemberRead]:
    return await repository.list_members(session, project_id)


async def update_member(
    session: AsyncSession,
    user_id: UserId,
    project_id: ProjectId,
    membership_id: MembershipId,
    data: UpdateMemberRequest,
) -> MemberRead:
    """The membership is read back after the update; it is not found if it was
    deleted meanwhile."""
    async with session.begin():
        member = await get_other_member(session, user_id, project_id, membership_id)
        await check_changes(session, project_id, member, data)
        await repository.update_member(session, project_id, membership_id, data)
        return found(await repository.get_member(session, project_id, membership_id))


async def remove_member(session: AsyncSession, user_id: UserId, project_id: ProjectId, membership_id: MembershipId) -> None:
    async with session.begin():
        member = await get_other_member(session, user_id, project_id, membership_id)
        if member.is_owner:
            raise OwnerProtectedError
        if not await repository.delete_member(session, project_id, membership_id):
            raise MemberNotFoundError
