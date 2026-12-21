"""User identity and verification queries shared by account features."""

from sqlalchemy import Row, bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import User
from app.models.schema.types import Email, UserId

_GET_IDENTITY = select(User.auth0_user_id, User.email, User.email_verified).where(User.id == bindparam("user_id"))


async def get_identity(session: AsyncSession, user_id: UserId) -> Row | None:
    """The user's ``auth0_user_id``, ``email`` and ``email_verified``, or None
    when the user has been deleted since their token was issued."""
    return (await session.execute(_GET_IDENTITY, {"user_id": user_id})).one_or_none()


# ``email`` names a users column, so the address compared is ``verified_email``.
_SET_EMAIL_VERIFIED = (
    update(User)
    .where(User.id == bindparam("user_id"), User.email == bindparam("verified_email"))
    .values(email_verified=True)
    .execution_options(synchronize_session=False)
)


async def set_email_verified(session: AsyncSession, user_id: UserId, email: Email) -> None:
    """Only while ``email`` is still the user's address, so a verification of an
    address the user has since changed is not applied to the new one."""
    await session.execute(_SET_EMAIL_VERIFIED, {"user_id": user_id, "verified_email": email})
