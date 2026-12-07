"""Publishing a draft archives the version published before it; archiving the
published version leaves the survey unpublished. An archived version stays
archived.

Survey encryption keys are not provisioned here yet: they belong with the
submission-session work (encryption-architecture-idea/11-key-lifecycle.md)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.survey_publishing import repository
from app.features.survey_publishing.errors import (
    VersionAlreadyArchivedError,
    VersionHasNoContentError,
    VersionNotDraftError,
    VersionNotFoundError,
)
from app.models.orm import SurveyVersion
from app.models.schema.survey_versions import VersionRead
from app.models.schema.types import SurveyId


def check_publishable(version: SurveyVersion | None) -> SurveyVersion:
    if version is None:
        raise VersionNotFoundError
    if version.status != "draft":
        raise VersionNotDraftError
    if version.content is None:
        raise VersionHasNoContentError
    return version


def check_archivable(version: SurveyVersion | None) -> SurveyVersion:
    if version is None:
        raise VersionNotFoundError
    if version.status == "archived":
        raise VersionAlreadyArchivedError
    return version


async def publish_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionRead:
    async with session.begin():
        version = check_publishable(await repository.lock_version(session, survey_id, version_number))
        await repository.archive_published(session, survey_id)
        await repository.set_published_version(session, survey_id, version.id)
        return VersionRead.model_validate(await repository.set_status(session, version.id, "published"))


async def archive_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> VersionRead:
    async with session.begin():
        version = check_archivable(await repository.lock_version(session, survey_id, version_number))
        await repository.unpublish(session, survey_id, version.id)
        return VersionRead.model_validate(await repository.set_status(session, version.id, "archived"))
