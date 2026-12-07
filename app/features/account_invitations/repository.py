"""Invitation queries from the invitee's side. An invitation is the acting user's
when it is addressed to their email, compared case-insensitively."""

from sqlalchemy import Row, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.account_invitations.schemas import InvitationPreview, MembershipRead, MyInvitationRead
from app.models.orm import Project, ProjectInvitation, ProjectMembership, User
from app.models.schema.enums import ProjectInvitationStatus
from app.models.schema.types import Email, InvitationId, UserId


async def list_pending(session: AsyncSession, email: Email) -> list[MyInvitationRead]:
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
    return [MyInvitationRead.model_validate(row) for row in (await session.execute(statement)).mappings()]


async def find_by_token(session: AsyncSession, token_hash: str) -> InvitationId | None:
    return await session.scalar(select(ProjectInvitation.id).where(ProjectInvitation.token_hash == token_hash))


async def get_preview(session: AsyncSession, token_hash: str) -> InvitationPreview | None:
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
    return None if row is None else InvitationPreview.model_validate(row)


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


async def insert_membership(session: AsyncSession, user_id: UserId, invitation: Row) -> MembershipRead | None:
    """The user's new membership of the invitation's project, with its role, or
    None when they are already a member (the user-project unique constraint)."""
    statement = (
        insert(ProjectMembership)
        .values(project_id=invitation.project_id, user_id=user_id, role_id=invitation.role_id)
        .on_conflict_do_nothing(index_elements=[ProjectMembership.user_id, ProjectMembership.project_id])
        .returning(
            ProjectMembership.id,
            ProjectMembership.project_id,
            ProjectMembership.role_id,
            ProjectMembership.status,
            ProjectMembership.created_at.label("joined_at"),
        )
    )
    row = (await session.execute(statement)).mappings().one_or_none()
    return None if row is None else MembershipRead.model_validate(row)
