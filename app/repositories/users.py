"""User identity and verification queries shared by account features."""

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import User
from app.models.schema.types import Email, UserId


async def get_identity(session: AsyncSession, user_id: UserId) -> Row | None:
    """The user's ``auth0_user_id``, ``email`` and ``email_verified``, or None
    when the user has been deleted since their token was issued."""
    return (await session.execute(select(User.auth0_user_id, User.email, User.email_verified).where(User.id == user_id))).one_or_none()


async def set_email_verified(session: AsyncSession, user_id: UserId, email: Email) -> None:
    """Only while ``email`` is still the user's address, so a verification of an
    address the user has since changed is not applied to the new one."""
    await session.execute(update(User).where(User.id == user_id, User.email == email).values(email_verified=True))
