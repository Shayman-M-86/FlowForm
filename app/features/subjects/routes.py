"""Subjects and participants: every operation requires the project's manage-members permission."""

from litestar import Router, delete, get, patch, post
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.api.pagination import DEFAULT_PAGE_SIZE, PageNumber, PageSize, Search
from app.database.sessions import DbSession
from app.features.subjects import service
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
from app.models.schema.types import PathProjectId, PathSubjectId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


ROUTE = "/projects/{project_id:int}"


@get(ROUTE + "/subjects", opt=MANAGE_MEMBERS)
async def list_subjects(
    project_id: PathProjectId,
    core_session: DbSession,
    search: Search = None,
    page: PageNumber = 1,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
    canonical: CanonicalSubjectFilter = "canonical",
    is_participant: bool | None = None,
) -> SubjectPageResponse:
    """Newest first. ``canonical``: only unmerged subjects (default), only aliases, or all;
    ``is_participant``: only enrolled or unenrolled subjects; ``search`` matches subject codes and contact emails."""
    return await service.list_subjects(core_session, project_id, canonical, is_participant, search, page, page_size)


@get(ROUTE + "/subjects/{subject_id:uuid}", opt=MANAGE_MEMBERS)
async def get_subject(project_id: PathProjectId, subject_id: PathSubjectId, core_session: DbSession) -> SubjectResponse:
    return await service.get_subject(core_session, project_id, subject_id)


@patch(ROUTE + "/subjects/{subject_id:uuid}", opt=MANAGE_MEMBERS)
async def update_subject(
    project_id: PathProjectId, subject_id: PathSubjectId, data: JSONBody[UpdateSubjectRequest], core_session: DbSession
) -> SubjectResponse:
    return await service.update_subject(core_session, project_id, subject_id, data)


router = Router(
    path="",
    route_handlers=[list_subjects, get_subject, update_subject],
    guards=[require_permission],
    tags=["Subjects"],
)


@get(ROUTE + "/participants", opt=MANAGE_MEMBERS)
async def list_participants(
    project_id: PathProjectId, core_session: DbSession, search: Search = None, page: PageNumber = 1, page_size: PageSize = DEFAULT_PAGE_SIZE
) -> ParticipantPageResponse:
    """Latest enrolled first; ``search`` matches subject codes and emails."""
    return await service.list_participants(core_session, project_id, search, page, page_size)


@post(ROUTE + "/participants", opt=MANAGE_MEMBERS)
async def create_participant(project_id: PathProjectId, data: JSONBody[CreateParticipantRequest], core_session: DbSession) -> ParticipantResponse:
    return await service.create_participant(core_session, project_id, data)


@patch(ROUTE + "/participants/{participant_id:uuid}", opt=MANAGE_MEMBERS)
async def update_participant(
    project_id: PathProjectId, participant_id: PathSubjectId, data: JSONBody[UpdateParticipantRequest], core_session: DbSession
) -> ParticipantResponse:
    return await service.update_participant(core_session, project_id, participant_id, data)


@delete(ROUTE + "/participants/{participant_id:uuid}", opt=MANAGE_MEMBERS)
async def remove_participant(project_id: PathProjectId, participant_id: PathSubjectId, core_session: DbSession) -> None:
    """Unenrols the participant; the subject and its history stay."""
    await service.remove_participant(core_session, project_id, participant_id)


participant_router = Router(
    path="",
    route_handlers=[list_participants, create_participant, update_participant, remove_participant],
    guards=[require_permission],
    tags=["Participants"],
)
