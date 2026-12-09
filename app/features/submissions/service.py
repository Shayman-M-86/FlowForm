from collections.abc import Sequence

from sqlalchemy import Row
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
from app.models.orm import EncryptedResponse, SubmissionSession, SurveyKeyVersion
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.validation.compile import compile_definitions
from app.models.schema.survey_document.validation.definitions import AnswerDefinition
from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot
from app.models.schema.survey_document.validation.validator import validate_snapshot
from app.models.schema.types import ProjectId, ResponseLocator, SubmissionSessionId, SurveyId, SurveyVersionId
from app.repositories import responses

type AnswerDefinitions = tuple[AnswerDefinition, ...]


def definitions_of(content: SurveyContent | None) -> AnswerDefinitions:
    """The answer definitions a stored response is checked against: a version
    with a stored response always has a document."""
    if content is None:
        raise InvalidProtectedMaterialError
    return compile_definitions(content)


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
            snapshot = await self.open_snapshot(locator, record, key, row, definitions_of(version.content))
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
        """Each batch of sessions is one read, its documents not read before one
        more, and its stored responses (when decrypting) one read of the response
        database: each version's document is parsed and compiled once."""
        rows = []
        after = None
        count = 0
        documents: dict[SurveyVersionId, SurveyContent | None] = {}
        definitions: dict[SurveyVersionId, AnswerDefinitions] = {}
        while batch := await repository.export_batch(session, project_id, survey_id, data.session_ids, after):
            count += len(batch)
            if count > 10000:
                raise ExportTooLargeError
            unread = {row.SubmissionSession.survey_version_id for row in batch} - documents.keys()
            if unread:
                documents |= await repository.get_documents(session, survey_id, unread)
            snapshots = await self.batch_snapshots(response_session, documents, definitions, batch) if data.include_decrypted_answer_values else {}
            for row in batch:
                record = row.SubmissionSession
                rows.extend(answer_rows(read_session(record, row.version_number), documents[record.survey_version_id], snapshots.get(record.id)))
            after = batch[-1].SubmissionSession.id
        return format_export(rows, data.format, survey_id)

    # flowcheck: ignore[FF-C-004] decrypting a batch reaches key recovery and hybrid decryption by design; its reads are one per batch
    async def batch_snapshots(
        self,
        response_session: AsyncSession,
        documents: dict[SurveyVersionId, SurveyContent | None],
        definitions: dict[SurveyVersionId, AnswerDefinitions],
        batch: Sequence[Row],
    ) -> dict[SubmissionSessionId, SubmissionSnapshot]:
        """The batch's decrypted snapshots, by session, from one read of their stored responses."""
        locators = {row.SubmissionSession.id: await self.recovery.locator(row.SubmissionSession, row.SurveyKeyVersion) for row in batch}
        stored = await responses.get_responses(response_session, locators.values())
        snapshots = {}
        for row in batch:
            record, locator = row.SubmissionSession, locators[row.SubmissionSession.id]
            if (response := stored.get(bytes(locator))) is None:
                continue
            version_id = record.survey_version_id
            if version_id not in definitions:
                definitions[version_id] = definitions_of(documents[version_id])
            snapshots[record.id] = await self.open_snapshot(locator, record, row.SurveyKeyVersion, response, definitions[version_id])
        return snapshots

    async def open_snapshot(
        self, locator: ResponseLocator, record: SubmissionSession, key: SurveyKeyVersion, row: EncryptedResponse, definitions: AnswerDefinitions
    ) -> SubmissionSnapshot:
        """A stored response decrypted and checked against its version's answer definitions."""
        snapshot = await self.recovery.decrypt(record, key, row, locator)
        try:
            validate_snapshot(snapshot, definitions)
        except ValueError as error:
            raise InvalidProtectedMaterialError from error
        return snapshot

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
