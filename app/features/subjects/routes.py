"""Subjects: every operation requires the project's manage-members permission."""

from litestar import Router, get, patch
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.api.pagination import DEFAULT_PAGE_SIZE, Page, PageNumber, PageSize, Search
from app.database.sessions import DbSession
from app.features.subjects import service
from app.features.subjects.schemas import SubjectRead, UpdateSubjectRequest
from app.models.schema.enums import CanonicalSubjectFilter
from app.models.schema.types import PathProjectId, PathSubjectId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


@get(opt=MANAGE_MEMBERS)
async def list_subjects(
    project_id: PathProjectId,
    core_session: DbSession,
    search: Search = None,
    page: PageNumber = 1,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
    canonical: CanonicalSubjectFilter = "canonical",
    is_participant: bool | None = None,
) -> Page[SubjectRead]:
    """Newest first. ``canonical``: only unmerged subjects (default), only aliases, or all;
    ``is_participant``: only enrolled or unenrolled subjects; ``search`` matches subject codes and contact emails."""
    return await service.list_subjects(core_session, project_id, canonical, is_participant, search, page, page_size)


@get("/{subject_id:uuid}", opt=MANAGE_MEMBERS)
async def get_subject(project_id: PathProjectId, subject_id: PathSubjectId, core_session: DbSession) -> SubjectRead:
    return await service.get_subject(core_session, project_id, subject_id)


@patch("/{subject_id:uuid}", opt=MANAGE_MEMBERS)
async def update_subject(
    project_id: PathProjectId, subject_id: PathSubjectId, data: JSONBody[UpdateSubjectRequest], core_session: DbSession
) -> SubjectRead:
    return await service.update_subject(core_session, project_id, subject_id, data)


router = Router(
    path="/projects/{project_id:int}/subjects",
    route_handlers=[list_subjects, get_subject, update_subject],
    guards=[require_permission],
    tags=["Subjects"],
)
