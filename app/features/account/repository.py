"""Queries on ``users`` rows: provisioning, and the acting user's own row; and
invitation queries from the invitee's side. An invitation is the acting user's
when it is addressed to their email, compared case-insensitively."""

from sqlalchemy import Row, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.integrity import constraint_errors
from app.features.account.errors import AlreadyMemberError
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse, MyInvitationResponse, ProvisionUserRequest
from app.models.orm import Project, ProjectInvitation, ProjectMembership, ProjectRole, User
from app.models.schema.enums import ProjectInvitationStatus
from app.models.schema.responses import from_row
from app.models.schema.types import DisplayName, Email, InvitationId, UserId

MEMBERSHIP_CONSTRAINTS = {"uq_project_memberships_user_project": AlreadyMemberError}


async def get_account(session: AsyncSession, user_id: UserId) -> Row | None:
    """The user's ``id``, ``auth0_user_id``, ``email``, ``display_name`` and ``email_verified``."""
    statement = select(User.id, User.auth0_user_id, User.email, User.display_name, User.email_verified).where(User.id == user_id)
    return (await session.execute(statement)).one_or_none()


async def set_display_name(session: AsyncSession, user_id: UserId, display_name: DisplayName) -> None:
    await session.execute(update(User).where(User.id == user_id).values(display_name=display_name))


async def change_email(session: AsyncSession, user_id: UserId, email: Email) -> None:
    """A new address is unverified until the user proves it."""
    await session.execute(update(User).where(User.id == user_id).values(email=email, email_verified=False))


async def owns_projects(session: AsyncSession, user_id: UserId) -> bool:
    """Whether the user holds the Owner role (the system role) in any project."""
    owner = exists().where(
        ProjectMembership.user_id == user_id,
        ProjectRole.project_id == ProjectMembership.project_id,
        ProjectRole.id == ProjectMembership.role_id,
        ProjectRole.is_system_role,
    )
    return bool(await session.scalar(select(owner)))


async def delete_user(session: AsyncSession, user_id: UserId) -> None:
    """Memberships go with the user; references elsewhere are cleared (``SCHEMA.md``)."""
    await session.execute(delete(User).where(User.id == user_id))


async def create_or_get_user(session: AsyncSession, user: ProvisionUserRequest) -> UserId:
    """Insert the user unless one already has this Auth0 ID; return its ID either way.

    A concurrent insert of the same Auth0 ID waits for the other transaction,
    then conflicts, so one Auth0 user never gets two rows. An existing row is
    left unchanged.
    """
    created = await session.scalar(
        insert(User)
        .values(
            auth0_user_id=user.auth0_user_id,
            email=user.email,
            email_verified=user.email_verified,
            display_name=user.display_name,
        )
        .on_conflict_do_nothing(index_elements=[User.auth0_user_id])
        .returning(User.id)
    )
    if created is not None:
        return created
    return (await session.execute(select(User.id).where(User.auth0_user_id == user.auth0_user_id))).scalar_one()


# ── Invitations ───────────────────────────────────────────────────────────────


async def list_pending(session: AsyncSession, email: Email) -> list[MyInvitationResponse]:
    statement = (
        select(
            ProjectInvitation.id,
            ProjectInvitation.project_id,
            Project.name.label("project_name"),
            ProjectInvitation.role_id,
            ProjectInvitation.invite_message.label("message"),
            ProjectInvitation.invited_by_user_id,
            User.display_name.label("invited_by_name"),
            ProjectInvitation.expires_at,
            ProjectInvitation.created_at,
        )
        .join(Project, Project.id == ProjectInvitation.project_id)
        .outerjoin(User, User.id == ProjectInvitation.invited_by_user_id)
        .where(func.lower(ProjectInvitation.invited_email) == email.lower(), ProjectInvitation.status == "pending")
        .order_by(ProjectInvitation.created_at, ProjectInvitation.id)
    )
    return [from_row(MyInvitationResponse, row) for row in (await session.execute(statement)).mappings()]


async def find_by_token(session: AsyncSession, token_hash: str) -> InvitationId | None:
    return await session.scalar(select(ProjectInvitation.id).where(ProjectInvitation.token_hash == token_hash))


async def get_preview(session: AsyncSession, token_hash: str) -> InvitationPreviewResponse | None:
    statement = (
        select(
            ProjectInvitation.invited_email.label("email"),
            Project.name.label("project_name"),
            User.display_name.label("invited_by_name"),
            ProjectInvitation.status,
            ProjectInvitation.expires_at,
        )
        .join(Project, Project.id == ProjectInvitation.project_id)
        .outerjoin(User, User.id == ProjectInvitation.invited_by_user_id)
        .where(ProjectInvitation.token_hash == token_hash)
    )
    row = (await session.execute(statement)).mappings().one_or_none()
    return None if row is None else from_row(InvitationPreviewResponse, row)


async def accept_pending(session: AsyncSession, user_id: UserId, email: Email, invitation_id: InvitationId) -> Row | None:
    """Mark the invitation accepted by the user. Its ``project_id`` and
    ``role_id``, or None when no pending invitation with this id is addressed to
    ``email``."""
    statement = (
        update(ProjectInvitation)
        .where(
            ProjectInvitation.id == invitation_id, func.lower(ProjectInvitation.invited_email) == email.lower(), ProjectInvitation.status == "pending"
        )
        .values(status="accepted", accepted_by_user_id=user_id, accepted_at=func.now())
        .returning(ProjectInvitation.project_id, ProjectInvitation.role_id)
    )
    return (await session.execute(statement)).one_or_none()


async def decline_pending(session: AsyncSession, email: Email, invitation_id: InvitationId) -> bool:
    """Whether a pending invitation with this id, addressed to ``email``, was declined."""
    statement = (
        update(ProjectInvitation)
        .where(
            ProjectInvitation.id == invitation_id, func.lower(ProjectInvitation.invited_email) == email.lower(), ProjectInvitation.status == "pending"
        )
        .values(status="declined")
        .returning(ProjectInvitation.id)
    )
    return await session.scalar(statement) is not None


async def get_status(session: AsyncSession, email: Email, invitation_id: InvitationId) -> ProjectInvitationStatus | None:
    """The status of the invitation with this id addressed to ``email``, or None when there is none."""
    return await session.scalar(
        select(ProjectInvitation.status).where(ProjectInvitation.id == invitation_id, func.lower(ProjectInvitation.invited_email) == email.lower())
    )


async def insert_membership(session: AsyncSession, user_id: UserId, invitation: Row) -> MembershipResponse:
    """The user's new membership of the invitation's project, with its role."""
    statement = (
        insert(ProjectMembership)
        .values(project_id=invitation.project_id, user_id=user_id, role_id=invitation.role_id)
        .returning(
            ProjectMembership.id,
            ProjectMembership.project_id,
            ProjectMembership.role_id,
            ProjectMembership.status,
            ProjectMembership.created_at.label("joined_at"),
        )
    )
    with constraint_errors(MEMBERSHIP_CONSTRAINTS):
        row = (await session.execute(statement)).mappings().one()
    return from_row(MembershipResponse, row)
