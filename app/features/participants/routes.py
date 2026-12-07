"""Participants: every operation requires the project's manage-members permission."""

from litestar import Router, delete, get, patch, post
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.api.pagination import DEFAULT_PAGE_SIZE, Page, PageNumber, PageSize, Search
from app.database.sessions import DbSession
from app.features.participants import service
from app.features.participants.schemas import CreateParticipantRequest, ParticipantRead, UpdateParticipantRequest
from app.models.schema.types import PathProjectId, PathSubjectId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


@get(opt=MANAGE_MEMBERS)
async def list_participants(
    project_id: PathProjectId, core_session: DbSession, search: Search = None, page: PageNumber = 1, page_size: PageSize = DEFAULT_PAGE_SIZE
) -> Page[ParticipantRead]:
    """Latest enrolled first; ``search`` matches subject codes and emails."""
    return await service.list_participants(core_session, project_id, search, page, page_size)


@post(opt=MANAGE_MEMBERS)
async def create_participant(project_id: PathProjectId, data: JSONBody[CreateParticipantRequest], core_session: DbSession) -> ParticipantRead:
    return await service.create_participant(core_session, project_id, data)


@patch("/{participant_id:uuid}", opt=MANAGE_MEMBERS)
async def update_participant(
    project_id: PathProjectId, participant_id: PathSubjectId, data: JSONBody[UpdateParticipantRequest], core_session: DbSession
) -> ParticipantRead:
    return await service.update_participant(core_session, project_id, participant_id, data)


@delete("/{participant_id:uuid}", opt=MANAGE_MEMBERS)
async def remove_participant(project_id: PathProjectId, participant_id: PathSubjectId, core_session: DbSession) -> None:
    """Unenrols the participant; the subject and its history stay."""
    await service.remove_participant(core_session, project_id, participant_id)


router = Router(
    path="/projects/{project_id:int}/participants",
    route_handlers=[list_participants, create_participant, update_participant, remove_participant],
    guards=[require_permission],
    tags=["Participants"],
)
