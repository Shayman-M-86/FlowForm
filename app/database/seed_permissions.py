"""Seed the permission catalogue after creating the core schema.

Run explicitly with ``uv run --env-file .env python -m app.database.seed_permissions``.
Existing rows are preserved; startup and ordinary requests never seed data.
"""

import asyncio

from sqlalchemy.dialects.postgresql import insert

from app.core.settings import DatabaseCommandSettings
from app.database.config import database_config
from app.models.orm import Permission
from app.models.schema.permissions import PERMISSIONS


async def seed_permissions() -> None:
    settings = DatabaseCommandSettings()
    core = database_config(settings.database["core"], "core")
    async with core.resources(), core.get_session() as session, session.begin():
        await session.execute(
            insert(Permission).values([{"name": name} for name in PERMISSIONS.all()]).on_conflict_do_nothing(index_elements=[Permission.name])
        )


if __name__ == "__main__":
    asyncio.run(seed_permissions())
