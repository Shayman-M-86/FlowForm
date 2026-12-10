"""Survey version drafting and publishing. Creating a version takes the
survey's lock, so version numbers are given one at a time. A draft is edited
whole, each save over the revision the editor read.

Publishing a draft archives the version published before it; archiving the
published version leaves the survey unpublished. An archived version stays
archived. A survey's first publication also creates its first encryption key,
so every published survey can start submission sessions; without configured
KMS keys that publication is refused."""

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.features.surveys.errors import (
    RevisionConflictError,
    VersionAlreadyArchivedError,
    VersionHasNoContentError,
    VersionNotDraftError,
    VersionNotFoundError,
    VersionNotPublishableError,
    VersionTooLargeToSubmitError,
)
from app.features.surveys.repositories import publishing
from app.features.surveys.repositories import versions as repository
from app.features.surveys.schemas import CreateVersionRequest, SaveContentRequest, VersionDetailResponse, VersionResponse
from app.features.surveys.services.compilation import DefinitionsTooLargeError, compile_claim
from app.models.orm import SurveyVersion
from app.models.schema.responses import from_row, stored_document
from app.models.schema.survey_document import SurveyContent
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


async def list_versions(session: AsyncSession, survey_id: SurveyId) -> list[VersionResponse]:
    return [from_row(VersionResponse, version) for version in await repository.list_versions(session, survey_id)]


async def get_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionDetailResponse:
    """The version and its document, sent as the JSON text it is stored as."""
    row = await repository.get_version_detail(session, survey_id, version_number)
    if row is None:
        raise VersionNotFoundError
    version = row.SurveyVersion
    return VersionDetailResponse(
        id=version.id,
        version_number=version.version_number,
        revision=version.revision,
        status=version.status,
        published_at=version.published_at,
        created_at=version.created_at,
        updated_at=version.updated_at,
        content=None if row.content_json is None else stored_document(row.content_json),
    )


async def start_content(session: AsyncSession, survey_id: SurveyId, data: CreateVersionRequest | None) -> SurveyContent | None:
    """What a new draft starts with: nothing, or the content of version ``copy_from``."""
    if data is None or data.copy_from is None:
        return None
    return found(await repository.get_version(session, survey_id, data.copy_from)).content


async def create_version(session: AsyncSession, user_id: UserId, survey_id: SurveyId, data: CreateVersionRequest | None) -> VersionResponse:
    async with session.begin():
        await repository.lock_survey(session, survey_id)
        content = await start_content(session, survey_id, data)
        return from_row(VersionResponse, await repository.create_version(session, user_id, survey_id, content))


async def save_content(session: AsyncSession, survey_id: SurveyId, version_number: int, data: SaveContentRequest) -> VersionResponse:
    async with session.begin():
        version = found(await repository.lock_version(session, survey_id, version_number))
        check_revision(version, data.expected_revision)
        return from_row(VersionResponse, await repository.save_content(session, version.id, data.content))


def check_publishable(locked: Row | None) -> tuple[Row, str]:
    """The locked row and its compiled answer definitions. Compiling here, not
    at each session start, refuses a survey too large to submit to its author."""
    if locked is None:
        raise VersionNotFoundError
    if locked.SurveyVersion.status != "draft":
        raise VersionNotPublishableError
    if locked.content_json is None:
        raise VersionHasNoContentError
    try:
        return locked, compile_claim(SurveyContent.model_validate_json(locked.content_json))
    except DefinitionsTooLargeError as error:
        raise VersionTooLargeToSubmitError from error


def check_archivable(version: SurveyVersion | None) -> SurveyVersion:
    version = found(version)
    if version.status == "archived":
        raise VersionAlreadyArchivedError
    return version


async def archive_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionResponse:
    async with session.begin():
        version = check_archivable(await publishing.lock_for_archiving(session, survey_id, version_number))
        await publishing.unpublish(session, survey_id, version.id)
        return from_row(VersionResponse, await publishing.set_status(session, version.id, "archived"))


class SurveyPublishService(FeatureService):
    dependency_key = "survey_publish_service"

    def __init__(self, keys: SurveyKeys) -> None:
        self.keys = keys

    async def publish_version(self, session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionResponse:
        async with session.begin():
            locked, definitions = check_publishable(await publishing.lock_for_publishing(session, survey_id, version_number))
            if not locked.has_key:
                await publishing.insert_key(session, await self.keys.create(survey_id, locked.next_key_version))
            await publishing.archive_published(session, survey_id)
            await publishing.set_published_version(session, survey_id, locked.SurveyVersion.id)
            return from_row(VersionResponse, await publishing.set_published(session, locked.SurveyVersion.id, definitions))
