"""Subject workflows: subjects are read and changed here. They are created by
enrolment and recognition. A participant is a subject enrolled in the project:
creating one makes an enrolled subject, and removing one unenrols it, keeping
the subject and its history."""

from secrets import token_urlsafe

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.pagination import offset
from app.features.subjects import repository
from app.features.subjects.errors import ParticipantNotFoundError, SubjectNotFoundError
from app.features.subjects.schemas import (
    CreateParticipantRequest,
    ParticipantPageResponse,
    ParticipantResponse,
    SubjectPageResponse,
    SubjectResponse,
    UpdateParticipantRequest,
    UpdateSubjectRequest,
)
from app.models.schema.enums import CanonicalSubjectFilter
from app.models.schema.responses import from_row
from app.models.schema.types import ProjectId, SubjectId


async def list_subjects(
    session: AsyncSession,
    project_id: ProjectId,
    canonical: CanonicalSubjectFilter,
    is_participant: bool | None,
    search: str | None,
    page: int,
    page_size: int,
) -> SubjectPageResponse:
    items, total = await repository.list_subjects(session, project_id, canonical, is_participant, search, offset(page, page_size), page_size)
    if total is None:
        total = await repository.count_subjects(session, project_id, canonical, is_participant, search) if page > 1 else 0
    return SubjectPageResponse(items=items, total=total, page=page, page_size=page_size)


async def get_subject(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> SubjectResponse:
    subject = await repository.get_subject(session, project_id, subject_id)
    if subject is None:
        raise SubjectNotFoundError
    return from_row(SubjectResponse, subject)


async def update_subject(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, data: UpdateSubjectRequest) -> SubjectResponse:
    async with session.begin():
        subject = await repository.update_subject(session, project_id, subject_id, data.model_dump(exclude_unset=True))
    if subject is None:
        raise SubjectNotFoundError
    return from_row(SubjectResponse, subject)


async def list_participants(session: AsyncSession, project_id: ProjectId, search: str | None, page: int, page_size: int) -> ParticipantPageResponse:
    items, total = await repository.list_participants(session, project_id, search, offset(page, page_size), page_size)
    if total is None:
        total = await repository.count_participants(session, project_id, search) if page > 1 else 0
    return ParticipantPageResponse(items=items, total=total, page=page, page_size=page_size)


async def create_participant(session: AsyncSession, project_id: ProjectId, data: CreateParticipantRequest) -> ParticipantResponse:
    columns = data.model_dump(by_alias=True) | {"subject_code": data.subject_code or f"sub_{token_urlsafe(9)}"}
    async with session.begin():
        return await repository.insert_participant(session, project_id, columns)


async def update_participant(
    session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, data: UpdateParticipantRequest
) -> ParticipantResponse:
    async with session.begin():
        participant = await repository.update_participant(session, project_id, subject_id, data.model_dump(exclude_unset=True, by_alias=True))
    if participant is None:
        raise ParticipantNotFoundError
    return participant


async def remove_participant(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> None:
    async with session.begin():
        if not await repository.unenrol(session, project_id, subject_id):
            raise ParticipantNotFoundError
