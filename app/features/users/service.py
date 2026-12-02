from sqlalchemy.ext.asyncio import AsyncSession

from app.features.users import repository
from app.features.users.schemas import ProvisionedUser, ProvisionUserRequest


async def provision_user(session: AsyncSession, user: ProvisionUserRequest) -> ProvisionedUser:
    async with session.begin():
        user_id = await repository.create_or_get_user(session, user)
    return ProvisionedUser(user_id=user_id)
