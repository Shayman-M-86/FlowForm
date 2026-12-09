from sqlalchemy.ext.asyncio import AsyncSession

from app.api.pagination import Page, offset
from app.api.services import FeatureService
from app.capabilities.encryption.errors import InvalidProtectedMaterialError
from app.capabilities.encryption.recovery import ResponseRecovery
from app.features.submission_results import repository
from app.features.submission_results.errors import ResponseNotFoundError
from app.features.submission_results.schemas import ResponseRead, SessionRead
from app.models.schema.survey_document.validation.compile import compile_definitions
from app.models.schema.survey_document.validation.validator import validate_snapshot
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId
from app.repositories import responses


class ResultService(FeatureService):
    dependency_key = "submission_result_service"

    def __init__(self, recovery: ResponseRecovery) -> None:
        self.recovery = recovery

    async def list(self, session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, page: int, page_size: int) -> Page[SessionRead]:
        records = await repository.list_sessions(session, project_id, survey_id, offset(page, page_size), page_size)
        total = await repository.count_sessions(session, project_id, survey_id)
        return Page(items=[SessionRead.model_validate(record) for record in records], total=total, page=page, page_size=page_size)

    async def get(
        self, session: AsyncSession, response_session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId
    ) -> ResponseRead:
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
        return ResponseRead(session=SessionRead.model_validate(record), revision=str(row.revision) if row else None, snapshot=snapshot)
