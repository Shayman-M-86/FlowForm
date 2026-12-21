"""Project invitation queries, each scoped to the invitation's project. Email
addresses are compared case-insensitively."""

from sqlalchemy import Row, String, bindparam, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.database.integrity import constraint_errors
from app.features.projects.errors import ProjectNotFoundError, ProjectRoleNotFoundError
from app.features.projects.schemas import InvitationResponse, SendInvitationRequest
from app.models.orm import Project, ProjectInvitation, ProjectMembership, ProjectRole, User
from app.models.schema.responses import from_row
from app.models.schema.types import InvitationId, ProjectId, UserId

# The columns of ``InvitationResponse`` an invitation row holds; the inviter's name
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
    "project_invitations_project_id_fkey": ProjectNotFoundError,
    "fk_project_invitations_role_same_project": ProjectRoleNotFoundError,
}

_LIST_PENDING = (
    select(*INVITATION_COLUMNS, User.display_name.label("invited_by_name"))
    .outerjoin(User, User.id == ProjectInvitation.invited_by_user_id)
    .where(ProjectInvitation.project_id == bindparam("project_id"), ProjectInvitation.status == "pending")
    .order_by(ProjectInvitation.created_at, ProjectInvitation.id)
)


async def list_pending(session: AsyncSession, project_id: ProjectId) -> list[InvitationResponse]:
    rows = (await session.execute(_LIST_PENDING, {"project_id": project_id})).mappings()
    return [from_row(InvitationResponse, row) for row in rows]


_GET_SEND_FACTS = select(
    Project.name.label("project_name"),
    exists()
    .where(
        ProjectMembership.project_id == bindparam("project_id"),
        ProjectMembership.user_id == User.id,
        func.lower(User.email) == bindparam("email", type_=String),
    )
    .label("is_member"),
    select(ProjectRole.is_system_role)
    .where(ProjectRole.project_id == bindparam("project_id"), ProjectRole.id == bindparam("role_id"))
    .scalar_subquery()
    .label("role_is_system"),
).where(Project.id == bindparam("project_id"))


async def get_send_facts(session: AsyncSession, project_id: ProjectId, data: SendInvitationRequest) -> Row | None:
    """What the sending rules need: ``project_name``, ``is_member`` (the address
    is a member's), ``role_is_system`` (NULL when the project has no such role,
    or none was asked for). None when the project does not exist. Nothing is
    locked: the insert's foreign keys hold the project and role."""
    parameters = {"project_id": project_id, "email": data.email.lower(), "role_id": data.role_id}
    return (await session.execute(_GET_SEND_FACTS, parameters)).one_or_none()


_INSERT_INVITATION = (
    insert(ProjectInvitation)
    .values(
        project_id=bindparam("project_id"),
        invited_email=bindparam("email"),
        role_id=bindparam("role_id"),
        invited_by_user_id=bindparam("user_id"),
        invite_message=bindparam("message"),
        token_hash=bindparam("token_hash"),
    )
    .on_conflict_do_nothing(
        index_elements=[ProjectInvitation.project_id, func.lower(ProjectInvitation.invited_email)],
        # A literal, not a parameter: PostgreSQL matches the partial index by its predicate.
        index_where=text("status = 'pending'"),
    )
    .returning(
        *INVITATION_COLUMNS,
        select(User.display_name).where(User.id == bindparam("user_id")).scalar_subquery().label("invited_by_name"),
    )
    .execution_options(dml_strategy="orm")
)


async def insert_invitation(
    session: AsyncSession,
    user_id: UserId,
    project_id: ProjectId,
    data: SendInvitationRequest,
    token_hash: str,
) -> InvitationResponse | None:
    """The inserted invitation, or None when the
    address already has a pending invitation to the project (the pending-email
    index, so concurrent sends cannot both insert). A project or role deleted
    since ``get_send_facts`` read it is not found."""
    parameters = {
        "project_id": project_id,
        "email": data.email,
        "role_id": data.role_id,
        "user_id": user_id,
        "message": data.message,
        "token_hash": token_hash,
    }
    with constraint_errors(MISSING_REFERENCE):
        row = (await session.execute(_INSERT_INVITATION, parameters)).mappings().one_or_none()
    return None if row is None else from_row(InvitationResponse, row)


# ``project_id`` names a project_invitations column, so the project is ``where_project_id``.
_REVOKE_PENDING = (
    update(ProjectInvitation)
    .where(
        ProjectInvitation.project_id == bindparam("where_project_id"),
        ProjectInvitation.id == bindparam("invitation_id"),
        ProjectInvitation.status == "pending",
    )
    .values(status="revoked")
    .returning(ProjectInvitation.id)
    .execution_options(synchronize_session=False)
)
_INVITATION_EXISTS = select(
    exists().where(ProjectInvitation.project_id == bindparam("project_id"), ProjectInvitation.id == bindparam("invitation_id"))
)


async def revoke_pending(session: AsyncSession, project_id: ProjectId, invitation_id: InvitationId) -> bool | None:
    """Whether the invitation was pending and is now revoked, or None when the
    project has no such invitation. Existence is checked only when nothing was
    revoked."""
    if await session.scalar(_REVOKE_PENDING, {"where_project_id": project_id, "invitation_id": invitation_id}) is not None:
        return True
    found = await session.scalar(_INVITATION_EXISTS, {"project_id": project_id, "invitation_id": invitation_id})
    return False if found else None
