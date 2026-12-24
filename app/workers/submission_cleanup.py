"""Explicit, bounded retention job: response deletion commits before core deletion.

Run with `python -m app.core.submission_cleanup --retention-days 30`.
Completed and unfinished attempts use the same explicit retention interval.
The retained session is the retry record after a crash between database commits.
"""

from datetime import datetime

from asyncpg import Connection

from app.capabilities.encryption.recovery import ResponseRecovery
from app.models.schema.recovery import LocatorMaterial
from app.repositories import responses

IN_FLIGHT_GRACE_SECONDS = 300

_EXPIRED_SESSIONS = """
    SELECT s.id, s.survey_id, s.key_version, s.protocol_version, s.store_namespace, s.protected_response_locator,
           k.protocol_version AS key_protocol_version, k.linkage_kms_key_arn, k.wrapped_linkage_private_key
    FROM submission_sessions s
    JOIN survey_key_versions k ON k.survey_id = s.survey_id AND k.version = s.key_version
    WHERE s.expires_at < $1 AND s.store_namespace = $2
    ORDER BY s.expires_at, s.id LIMIT $3
"""
_DELETE_SESSION = "DELETE FROM submission_sessions WHERE id = $1 AND expires_at < $2 AND store_namespace = $3 RETURNING id"


async def cleanup_batch(core: Connection, response: Connection, recovery: ResponseRecovery, cutoff: datetime, limit: int) -> int:
    """Recover outside the transaction. Only the worker that deletes a row erases its response."""
    rows = await core.fetch(_EXPIRED_SESSIONS, cutoff, recovery.namespace, limit)
    deleted = 0
    for row in rows:
        record = LocatorMaterial(**row)
        locator = await recovery.locator(record, record.linkage_key)
        async with core.transaction():
            if await core.fetchval(_DELETE_SESSION, record.id, cutoff, recovery.namespace) is None:
                continue
            async with response.transaction():
                await responses.delete_response(response, locator)
        deleted += 1
    return deleted
