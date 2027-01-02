from asyncpg import Connection

from app.api.pagination import offset
from app.api.services import FeatureService
from app.capabilities.encryption.recovery import ResponseRecovery
from app.features.submissions import repository
from app.features.submissions.errors import ExportTooLargeError, ResponseNotFoundError
from app.features.submissions.schemas import (
    ExportFields,
    ExportResultsRequest,
    ResultsExport,
    SubmissionResponse,
    SubmissionSessionPageResponse,
    read_session,
)
from app.features.submissions.services.export import answer_rows, batch_snapshots, format_export
from app.helpers import require
from app.integrations.live import LiveUpdates, answer_topic, survey_topic
from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.recovery import SessionMaterial
from app.models.schema.stored_response import StoredResponse
from app.models.schema.types import ProjectId, ResponseLocator, SubmissionSessionId, SurveyId, SurveyVersionId
from app.repositories import responses


async def recovered_response(
    recovery: ResponseRecovery, record: SessionMaterial, row: StoredResponse | None, locator: ResponseLocator
) -> SubmissionResponse:
    snapshot = await recovery.decrypt(record, record.key, row, locator) if row else None
    return SubmissionResponse(session=read_session(record), revision=str(row.revision) if row else None, snapshot=snapshot)


class ResultService(FeatureService):
    dependency_key = "submission_result_service"

    def __init__(self, recovery: ResponseRecovery, live: LiveUpdates | None = None) -> None:
        self.live = live
        self.recovery = recovery

    async def list(
        self, conn: Connection, project_id: ProjectId, survey_id: SurveyId, page: int, page_size: int, status: SubmissionSessionStatus | None = None
    ) -> SubmissionSessionPageResponse:
        records = await repository.list_sessions(conn, project_id, survey_id, offset(page, page_size), page_size, status)
        counts, last_activity = await repository.count_sessions(conn, project_id, survey_id)
        total = counts[status] if status else sum(counts.values())
        return SubmissionSessionPageResponse(items=records, total=total, page=page, page_size=page_size, counts=counts, last_activity=last_activity)

    async def get(
        self, conn: Connection, response_conn: Connection, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId
    ) -> SubmissionResponse:
        record = require(await repository.get_material(conn, project_id, survey_id, session_id), ResponseNotFoundError)
        key = record.key
        locator = await self.recovery.locator(record, key)
        row = await responses.get_response(response_conn, locator)
        return await recovered_response(self.recovery, record, row, locator)

    async def export(
        self,
        conn: Connection,
        response_conn: Connection,
        project_id: ProjectId,
        survey_id: SurveyId,
        data: ExportResultsRequest,
    ) -> ResultsExport:
        """Each batch of sessions is one read, its documents not read before one
        more, and its stored responses (when decrypting) one read of the response
        database: each version's field identities are extracted once without validating its document."""
        rows = []
        after = None
        count = 0
        fields: dict[SurveyVersionId, ExportFields] = {}
        while batch := await repository.export_batch(conn, project_id, survey_id, data.session_ids, after):
            count += len(batch)
            if count > 10000:
                raise ExportTooLargeError
            unread = {row.survey_version_id for row in batch} - fields.keys()
            if unread:
                fields |= await repository.get_export_fields(conn, survey_id, unread)
            snapshots = await batch_snapshots(response_conn, self.recovery, batch) if data.include_decrypted_answer_values else {}
            for record in batch:
                rows.extend(answer_rows(read_session(record), fields[record.survey_version_id], snapshots.get(record.id)))
            after = batch[-1].id
        return format_export(rows, data.format, survey_id)

    async def delete(
        self,
        conn: Connection,
        response_conn: Connection,
        project_id: ProjectId,
        survey_id: SurveyId,
        session_id: SubmissionSessionId,
    ) -> None:
        record = require(await repository.get_material(conn, project_id, survey_id, session_id), ResponseNotFoundError)
        locator = await self.recovery.locator(record, record.linkage_key)
        # Only the winning delete touches the response. Core commits last so a failed erase is retryable.
        async with conn.transaction():
            if not await repository.delete_session(conn, project_id, survey_id, session_id):
                raise ResponseNotFoundError
            async with response_conn.transaction():
                await responses.erase_response(response_conn, locator, record.protocol_version)
        if self.live:
            self.live.publish(survey_topic(survey_id), type="deleted")
            self.live.publish(answer_topic(locator), type="deleted")
