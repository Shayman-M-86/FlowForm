from sqlalchemy.ext.asyncio import AsyncSession

from app.api.pagination import offset
from app.api.services import FeatureService
from app.capabilities.encryption.errors import InvalidProtectedMaterialError
from app.capabilities.encryption.recovery import ResponseRecovery
from app.features.submissions import repository
from app.features.submissions.errors import ExportTooLargeError, ResponseNotFoundError
from app.features.submissions.schemas import (
    ExportResultsRequest,
    ResultsExport,
    SubmissionResponse,
    SubmissionSessionPageResponse,
    read_session,
)
from app.features.submissions.services.export import answer_rows, format_export
from app.models.schema.survey_document.validation.compile import compile_definitions
from app.models.schema.survey_document.validation.validator import validate_snapshot
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId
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
        snapshot = None
        if row is not None:
            snapshot = await self.recovery.decrypt(record, key, row, locator)
            if version.content is None:
                raise InvalidProtectedMaterialError
            try:
                validate_snapshot(snapshot, compile_definitions(version.content))
            except ValueError as error:
                raise InvalidProtectedMaterialError from error
        return SubmissionResponse(
            session=read_session(record, version.version_number), revision=str(row.revision) if row else None, snapshot=snapshot
        )

    async def export(
        self,
        session: AsyncSession,
        response_session: AsyncSession,
        project_id: ProjectId,
        survey_id: SurveyId,
        data: ExportResultsRequest,
    ) -> ResultsExport:
        rows = []
        after = None
        count = 0
        while records := await repository.export_batch(session, project_id, survey_id, data.session_ids, after):
            count += len(records)
            if count > 10000:
                raise ExportTooLargeError
            for record in records:
                material = await repository.get_material(session, project_id, survey_id, record.id)
                if material is None:
                    raise ResponseNotFoundError
                response = (
                    await self.get(session, response_session, project_id, survey_id, record.id) if data.include_decrypted_answer_values else None
                )
                rows.extend(answer_rows(read_session(record, material.SurveyVersion.version_number), material.SurveyVersion.content, response))
            after = records[-1].id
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
