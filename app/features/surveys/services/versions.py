"""Survey version drafting and publishing. Creating a version takes the
survey's lock, so version numbers are given one at a time. A draft is edited
whole, each save over the revision the editor read.

Publishing a draft archives the version published before it; archiving the
published version leaves the survey unpublished. An archived version stays
archived. Survey encryption keys are not provisioned here yet: they belong with
the submission-session work (encryption-architecture-idea/11-key-lifecycle.md)."""

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.surveys.errors import (
    RevisionConflictError,
    VersionAlreadyArchivedError,
    VersionHasNoContentError,
    VersionNotDraftError,
    VersionNotFoundError,
    VersionNotPublishableError,
)
from app.features.surveys.repositories import versions as repository
from app.features.surveys.schemas import CreateVersionRequest, SaveContentRequest, VersionDetailResponse
from app.models.orm import SurveyVersion
from app.models.schema.responses import from_row, stored_document
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_versions import VersionResponse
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


def check_publishable(locked: Row | None) -> SurveyVersion:
    if locked is None:
        raise VersionNotFoundError
    if locked.SurveyVersion.status != "draft":
        raise VersionNotPublishableError
    if not locked.has_content:
        raise VersionHasNoContentError
    return locked.SurveyVersion


def check_archivable(locked: Row | None) -> SurveyVersion:
    if locked is None:
        raise VersionNotFoundError
    if locked.SurveyVersion.status == "archived":
        raise VersionAlreadyArchivedError
    return locked.SurveyVersion


async def publish_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionResponse:
    async with session.begin():
        version = check_publishable(await repository.lock_for_publishing(session, survey_id, version_number))
        await repository.archive_published(session, survey_id)
        await repository.set_published_version(session, survey_id, version.id)
        return from_row(VersionResponse, await repository.set_status(session, version.id, "published"))


async def archive_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionResponse:
    async with session.begin():
        version = check_archivable(await repository.lock_for_publishing(session, survey_id, version_number))
        await repository.unpublish(session, survey_id, version.id)
        return from_row(VersionResponse, await repository.set_status(session, version.id, "archived"))
