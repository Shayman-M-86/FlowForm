"""User provisioning queries against the core database."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.users.schemas import ProvisionUserRequest
from app.models.orm import User
from app.models.schema.types import UserId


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
