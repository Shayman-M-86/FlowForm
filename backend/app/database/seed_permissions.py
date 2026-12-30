"""Seed the permission catalogue after creating the core schema.

Run explicitly with ``uv run --env-file .env python -m app.database.seed_permissions``.
Existing rows are preserved; startup and ordinary requests never seed data.
"""

import asyncio

from app.core.settings import DatabaseCommandSettings
from app.database.native import NativeDatabase
from app.models.schema.permissions import PERMISSIONS


async def seed_permissions() -> None:
    settings = DatabaseCommandSettings()
    core = NativeDatabase(settings.database["core"])
    async with core.resources(), core.acquire() as conn:
        await conn.execute(
            "INSERT INTO permissions (name) SELECT unnest($1::text[]) ON CONFLICT (name) DO NOTHING",
            list(PERMISSIONS.all()),
        )


if __name__ == "__main__":
    asyncio.run(seed_permissions())
