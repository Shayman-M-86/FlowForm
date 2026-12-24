"""Draft edits and publications use the revision read by the caller.

Publishing a draft archives the version published before it; archiving the
published version leaves the survey unpublished. An archived version stays
archived. A survey's first publication also creates its first encryption key,
so every published survey can start submission sessions; without configured
KMS keys that publication is refused."""

from asyncpg import Connection

from app.api.services import FeatureService
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.features.surveys.errors import (
    RevisionConflictError,
    VersionAlreadyArchivedError,
    VersionHasNoContentError,
    VersionNotDraftError,
    VersionNotFoundError,
    VersionNotPublishableError,
)
from app.features.surveys.repositories import publishing
from app.features.surveys.repositories import versions as repository
from app.features.surveys.schemas import CreateVersionRequest, SaveContentRequest, VersionDetailResponse, VersionResponse
from app.features.surveys.services.compilation import compile_claim
from app.helpers import require
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SurveyId, UserId


def found(version: VersionResponse | None) -> VersionResponse:
    return require(version, VersionNotFoundError)


async def list_versions(conn: Connection, survey_id: SurveyId) -> list[VersionResponse]:
    return await repository.list_versions(conn, survey_id)


async def get_version(conn: Connection, survey_id: SurveyId, version_number: int) -> VersionDetailResponse:
    """The version and its document, sent as the JSON text it is stored as."""
    return require(await repository.get_version_detail(conn, survey_id, version_number), VersionNotFoundError)


async def start_content(conn: Connection, survey_id: SurveyId, data: CreateVersionRequest | None) -> SurveyContent | None:
    """What a new draft starts with: nothing, or the content of version ``copy_from``."""
    if data is None or data.copy_from is None:
        return None
    return require(await repository.get_version(conn, survey_id, data.copy_from), VersionNotFoundError).content


async def create_version(conn: Connection, user_id: UserId, survey_id: SurveyId, data: CreateVersionRequest | None) -> VersionResponse:
    async with conn.transaction():
        content = await start_content(conn, survey_id, data)
        return await repository.create_version(conn, user_id, survey_id, content)


async def save_content(conn: Connection, survey_id: SurveyId, version_number: int, data: SaveContentRequest) -> VersionResponse:
    async with conn.transaction():
        saved = await repository.save_content(conn, survey_id, version_number, data.expected_revision, data.content)
        if saved is not None:
            return saved
        version = found(await repository.get_metadata(conn, survey_id, version_number))
        if version.status != "draft":
            raise VersionNotDraftError
        raise RevisionConflictError


def check_publishable(draft: publishing.Publication | None) -> tuple[publishing.Publication, str]:
    """The draft row and its answer definitions, compiled once at publication."""
    if draft is None:
        raise VersionNotFoundError
    if draft.status != "draft":
        raise VersionNotPublishableError
    if draft.content_json is None:
        raise VersionHasNoContentError
    return draft, compile_claim(SurveyContent.model_validate_json(draft.content_json))


async def archive_version(conn: Connection, survey_id: SurveyId, version_number: int) -> VersionResponse:
    async with conn.transaction():
        archived = await publishing.archive(conn, survey_id, version_number)
        if archived is not None:
            return archived
        version = found(await repository.get_metadata(conn, survey_id, version_number))
        if version.status == "archived":
            raise VersionAlreadyArchivedError
        raise RevisionConflictError


class SurveyPublishService(FeatureService):
    dependency_key = "survey_publish_service"

    def __init__(self, keys: SurveyKeys) -> None:
        self.keys = keys

    async def publish_version(self, conn: Connection, survey_id: SurveyId, version_number: int) -> VersionResponse:
        draft, definitions = check_publishable(await publishing.get_publication(conn, survey_id, version_number))
        key = None if draft.has_key else await self.keys.create(survey_id, draft.next_key_version)
        async with conn.transaction():
            if key is not None:
                await publishing.insert_key(conn, key)
            return await publishing.publish(conn, survey_id, draft, definitions)
