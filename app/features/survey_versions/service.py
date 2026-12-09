"""Survey version drafting. Creating a version takes the survey's lock, so
version numbers are given one at a time. A draft is edited whole, each save
over the revision the editor read. Publishing is ``survey_publishing``'s."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.survey_versions import repository
from app.features.survey_versions.errors import RevisionConflictError, VersionNotDraftError, VersionNotFoundError
from app.features.survey_versions.schemas import CreateVersionRequest, SaveContentRequest, VersionDetail
from app.models.orm import SurveyVersion
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_versions import VersionRead
from app.models.schema.types import SurveyId, UserId


def found(version: SurveyVersion | None) -> SurveyVersion:
    if version is None:
        raise VersionNotFoundError
    return version


def check_revision(version: SurveyVersion, expected_revision: int) -> None:
    if version.status != "draft":
        raise VersionNotDraftError
    if version.revision != expected_revision:
        raise RevisionConflictError


async def list_versions(session: AsyncSession, survey_id: SurveyId) -> list[VersionRead]:
    return [VersionRead.model_validate(version) for version in await repository.list_versions(session, survey_id)]


async def get_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionDetail:
    return VersionDetail.model_validate(found(await repository.get_version(session, survey_id, version_number)))


async def start_content(session: AsyncSession, survey_id: SurveyId, data: CreateVersionRequest | None) -> SurveyContent | None:
    """What a new draft starts with: nothing, or the content of version ``copy_from``."""
    if data is None or data.copy_from is None:
        return None
    return found(await repository.get_version(session, survey_id, data.copy_from)).content


async def create_version(session: AsyncSession, user_id: UserId, survey_id: SurveyId, data: CreateVersionRequest | None) -> VersionRead:
    async with session.begin():
        await repository.lock_survey(session, survey_id)
        content = await start_content(session, survey_id, data)
        return VersionRead.model_validate(await repository.create_version(session, user_id, survey_id, content))


async def save_content(session: AsyncSession, survey_id: SurveyId, version_number: int, data: SaveContentRequest) -> VersionRead:
    async with session.begin():
        version = found(await repository.lock_version(session, survey_id, version_number))
        check_revision(version, data.expected_revision)
        return VersionRead.model_validate(await repository.save_content(session, version.id, data.content))
