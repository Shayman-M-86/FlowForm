"""Explicit, bounded retention job: response deletion commits before core deletion.

Run with `python -m app.core.submission_cleanup --retention-days 30`.
Completed and unfinished attempts use the same explicit retention interval.
The retained session is the retry record after a crash between database commits.
"""

from datetime import datetime

from sqlalchemy import Integer, bindparam, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.encryption.recovery import ResponseRecovery
from app.models.orm import SubmissionSession, SurveyKeyVersion
from app.repositories import responses

IN_FLIGHT_GRACE_SECONDS = 300

_EXPIRED_SESSIONS = (
    select(SubmissionSession, SurveyKeyVersion)
    .join(
        SurveyKeyVersion,
        (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
    )
    .where(SubmissionSession.expires_at < bindparam("cutoff"), SubmissionSession.store_namespace == bindparam("namespace"))
    .order_by(SubmissionSession.expires_at, SubmissionSession.id)
    .limit(bindparam("limit", type_=Integer))
    .with_for_update(of=SubmissionSession, skip_locked=True)
)
_DELETE_SESSION = delete(SubmissionSession).where(SubmissionSession.id == bindparam("session_id")).execution_options(synchronize_session=False)


async def cleanup_batch(core: AsyncSession, response: AsyncSession, recovery: ResponseRecovery, cutoff: datetime, limit: int) -> int:
    """Each invocation owns a bounded transaction. Concurrent jobs skip locked rows."""
    async with core.begin():
        parameters = {"cutoff": cutoff, "namespace": recovery.namespace, "limit": limit}
        rows = (await core.execute(_EXPIRED_SESSIONS, parameters)).all()
        for row in rows:
            record = row.SubmissionSession
            locator = await recovery.locator(record, row.SurveyKeyVersion)
            async with response.begin():
                await responses.delete_response(response, locator)
            await core.execute(_DELETE_SESSION, {"session_id": record.id})
    return len(rows)
