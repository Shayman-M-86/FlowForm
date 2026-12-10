from sqlalchemy.ext.asyncio import AsyncSession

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
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId, SurveyVersionId
from app.repositories import responses


class ResultService(FeatureService):
    dependency_key = "submission_result_service"

    def __init__(self, recovery: ResponseRecovery) -> None:
        self.recovery = recovery

    async def list(
        self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, page: int, page_size: int
    ) -> SubmissionSessionPageResponse:
        records = await repository.list_sessions(session, project_id, survey_id, offset(page, page_size), page_size)
        total = await repository.count_sessions(session, project_id, survey_id)
        return SubmissionSessionPageResponse(
            items=[read_session(row.SubmissionSession, row.version_number) for row in records], total=total, page=page, page_size=page_size
        )

    async def get(
        self, session: AsyncSession, response_session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId
    ) -> SubmissionResponse:
        material = await repository.get_material(session, project_id, survey_id, session_id)
        if material is None:
            raise ResponseNotFoundError
        record, key, version = material.SubmissionSession, material.SurveyKeyVersion, material.SurveyVersion
        locator = await self.recovery.locator(record, key)
        row = await responses.get_response(response_session, locator)
        snapshot = await self.recovery.decrypt(record, key, row, locator) if row else None
        return SubmissionResponse(
            session=read_session(record, version.version_number),
            revision=str(row.revision) if row else None,
            snapshot=snapshot,
        )

    async def export(
        self,
        session: AsyncSession,
        response_session: AsyncSession,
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
        while batch := await repository.export_batch(session, project_id, survey_id, data.session_ids, after):
            count += len(batch)
            if count > 10000:
                raise ExportTooLargeError
            unread = {row.SubmissionSession.survey_version_id for row in batch} - fields.keys()
            if unread:
                fields |= await repository.get_export_fields(session, survey_id, unread)
            snapshots = await batch_snapshots(response_session, self.recovery, batch) if data.include_decrypted_answer_values else {}
            for row in batch:
                record = row.SubmissionSession
                rows.extend(answer_rows(read_session(record, row.version_number), fields[record.survey_version_id], snapshots.get(record.id)))
            after = batch[-1].SubmissionSession.id
        return format_export(rows, data.format, survey_id)

    async def delete(
        self,
        session: AsyncSession,
        response_session: AsyncSession,
        project_id: ProjectId,
        survey_id: SurveyId,
        session_id: SubmissionSessionId,
    ) -> None:
        # Keep core metadata until ciphertext erasure commits, so failures can be retried.
        async with session.begin():
            material = await repository.get_material(session, project_id, survey_id, session_id, lock=True)
            if material is None:
                raise ResponseNotFoundError
            record, key = material.SubmissionSession, material.SurveyKeyVersion
            locator = await self.recovery.locator(record, key)
            async with response_session.begin():
                await responses.erase_response(response_session, locator, record.protocol_version)
            await repository.delete_session(session, project_id, survey_id, session_id)
