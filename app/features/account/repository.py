"""Queries on the acting user's own ``users`` row."""

from sqlalchemy import Row, delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import ProjectMembership, ProjectRole, User
from app.models.schema.types import DisplayName, Email, UserId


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
