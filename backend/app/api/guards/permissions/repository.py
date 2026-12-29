"""Permission queries against the core database."""

from asyncpg import Connection

from app.api.guards.permissions.tokens import Grant
from app.models.schema.types import DatabaseId, UserId
from app.repositories.permissions import PROJECT_PERMISSIONS, SURVEY_PERMISSIONS


async def get_grant(conn: Connection, user_id: UserId, project_id: DatabaseId, survey_id: DatabaseId | None = None) -> Grant | None:
    if survey_id is None:
        rows = await conn.fetch(PROJECT_PERMISSIONS, user_id, project_id)
    else:
        rows = await conn.fetch(SURVEY_PERMISSIONS, user_id, project_id, survey_id)
    if not rows:
        return None
    return Grant(user_id=user_id, project_id=project_id, survey_id=survey_id, permissions=frozenset(row[0] for row in rows))
