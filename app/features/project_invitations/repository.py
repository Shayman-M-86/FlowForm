"""Project invitation queries, each scoped to the invitation's project. Email
addresses are compared case-insensitively."""

from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy import Row, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.features.project_invitations.errors import InvitationProjectNotFoundError, InvitationRoleNotFoundError
from app.features.project_invitations.schemas import InvitationRead, SendInvitationRequest
from app.models.orm import Project, ProjectInvitation, ProjectMembership, ProjectRole, User
from app.models.schema.types import InvitationId, ProjectId, UserId

# The columns of ``InvitationRead`` an invitation row holds; the inviter's name
# comes from ``users``.
INVITATION_COLUMNS = (
    ProjectInvitation.id,
    ProjectInvitation.invited_email.label("email"),
    ProjectInvitation.role_id,
    ProjectInvitation.invite_message.label("message"),
    ProjectInvitation.invited_by_user_id,
    ProjectInvitation.created_at,
)

# The insert's foreign keys hold the project and role until commit. One it
# violates names what was deleted after ``get_send_facts`` read it.
MISSING_REFERENCE: dict[str, type[NotFoundError]] = {
    "project_invitations_project_id_fkey": InvitationProjectNotFoundError,
    "fk_project_invitations_role_same_project": InvitationRoleNotFoundError,
}


def missing_reference(error: IntegrityError) -> type[NotFoundError] | None:
    cause = error.orig.__cause__ if error.orig is not None else None
    if isinstance(cause, ForeignKeyViolationError):
        return MISSING_REFERENCE.get(cause.as_dict().get("constraint_name", ""))
    return None


async def list_pending(session: AsyncSession, project_id: ProjectId) -> list[InvitationRead]:
    statement = (
        select(*INVITATION_COLUMNS, User.display_name.label("invited_by_name"))
        .outerjoin(User, User.id == ProjectInvitation.invited_by_user_id)
        .where(ProjectInvitation.project_id == project_id, ProjectInvitation.status == "pending")
        .order_by(ProjectInvitation.created_at, ProjectInvitation.id)
    )
    rows = (await session.execute(statement)).mappings()
    return [InvitationRead.model_validate(row) for row in rows]


async def get_send_facts(session: AsyncSession, project_id: ProjectId, data: SendInvitationRequest) -> Row | None:
    """What the sending rules need: ``project_name``, ``is_member`` (the address
    is a member's), ``role_is_system`` (NULL when the project has no such role,
    or none was asked for). None when the project does not exist. Nothing is
    locked: the insert's foreign keys hold the project and role."""
    is_member = exists().where(
        ProjectMembership.project_id == project_id,
        ProjectMembership.user_id == User.id,
        func.lower(User.email) == data.email.lower(),
    )
    role_is_system = select(ProjectRole.is_system_role).where(ProjectRole.project_id == project_id, ProjectRole.id == data.role_id).scalar_subquery()
    statement = select(
        Project.name.label("project_name"),
        is_member.label("is_member"),
        role_is_system.label("role_is_system"),
    ).where(Project.id == project_id)
    return (await session.execute(statement)).one_or_none()


async def insert_invitation(
    session: AsyncSession,
    user_id: UserId,
    project_id: ProjectId,
    data: SendInvitationRequest,
    token_hash: str,
) -> InvitationRead | None:
    """The inserted invitation, or None when the
    address already has a pending invitation to the project (the pending-email
    index, so concurrent sends cannot both insert). A project or role deleted
    since ``get_send_facts`` read it is not found."""
    statement = (
        insert(ProjectInvitation)
        .values(
            project_id=project_id,
            invited_email=data.email,
            role_id=data.role_id,
            invited_by_user_id=user_id,
            invite_message=data.message,
            token_hash=token_hash,
        )
        .on_conflict_do_nothing(
            index_elements=[ProjectInvitation.project_id, func.lower(ProjectInvitation.invited_email)],
            # A literal, not a parameter: PostgreSQL matches the partial index by its predicate.
            index_where=text("status = 'pending'"),
        )
        .returning(
            *INVITATION_COLUMNS,
            select(User.display_name).where(User.id == user_id).scalar_subquery().label("invited_by_name"),
        )
    )
    try:
        row = (await session.execute(statement)).mappings().one_or_none()
    except IntegrityError as error:
        missing = missing_reference(error)
        if missing is None:
            raise
        raise missing from error
    return None if row is None else InvitationRead.model_validate(row)


async def revoke_pending(session: AsyncSession, project_id: ProjectId, invitation_id: InvitationId) -> bool | None:
    """Whether the invitation was pending and is now revoked, or None when the
    project has no such invitation. Existence is checked only when nothing was
    revoked."""
    scope = (ProjectInvitation.project_id == project_id, ProjectInvitation.id == invitation_id)
    statement = (
        update(ProjectInvitation).where(*scope, ProjectInvitation.status == "pending").values(status="revoked").returning(ProjectInvitation.id)
    )
    if await session.scalar(statement) is not None:
        return True
    found = await session.scalar(select(exists().where(*scope)))
    return False if found else None
