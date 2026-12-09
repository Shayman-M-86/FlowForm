"""Survey links: viewing them, or a link's url, requires the survey's view
permission; changing or emailing them, its edit permission."""

from litestar import Router, delete, get, patch, post
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.surveys.schemas import CreateLinkRequest, LinkRead, LinkUrlRead, UpdateLinkRequest
from app.features.surveys.services.links import SurveyLinkService
from app.models.schema.types import PathProjectId, PathSurveyId, PathSurveyLinkId

VIEW = {"permission": PERMISSIONS.survey.view}
EDIT = {"permission": PERMISSIONS.survey.edit}


ROUTE = "/projects/{project_id:int}/surveys/{survey_id:int}"


@get(ROUTE + "/links", opt=VIEW)
async def list_links(
    project_id: PathProjectId, survey_id: PathSurveyId, core_session: DbSession, survey_link_service: NamedDependency[SurveyLinkService]
) -> list[LinkRead]:
    return await survey_link_service.list_links(core_session, project_id, survey_id)


@get(ROUTE + "/links/{link_id:uuid}/url", opt=VIEW)
async def get_url(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    link_id: PathSurveyLinkId,
    core_session: DbSession,
    survey_link_service: NamedDependency[SurveyLinkService],
) -> LinkUrlRead:
    """The link's respondent url, which carries its signed invitation. Link reads
    elsewhere never include it."""
    return await survey_link_service.get_url(core_session, project_id, survey_id, link_id)


@post(ROUTE + "/links", opt=EDIT)
async def create_link(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    data: JSONBody[CreateLinkRequest],
    core_session: DbSession,
    survey_link_service: NamedDependency[SurveyLinkService],
) -> LinkRead:
    return await survey_link_service.create_link(core_session, project_id, survey_id, data)


@patch(ROUTE + "/links/{link_id:uuid}", opt=EDIT)
async def update_link(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    link_id: PathSurveyLinkId,
    data: JSONBody[UpdateLinkRequest],
    core_session: DbSession,
    survey_link_service: NamedDependency[SurveyLinkService],
) -> LinkRead:
    return await survey_link_service.update_link(core_session, project_id, survey_id, link_id, data)


@delete(ROUTE + "/links/{link_id:uuid}", opt=EDIT)
async def delete_link(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    link_id: PathSurveyLinkId,
    core_session: DbSession,
    survey_link_service: NamedDependency[SurveyLinkService],
) -> None:
    await survey_link_service.delete_link(core_session, project_id, survey_id, link_id)


@post(ROUTE + "/links/{link_id:uuid}/send-email", status_code=200, opt=EDIT)
async def send_email(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    link_id: PathSurveyLinkId,
    core_session: DbSession,
    survey_link_service: NamedDependency[SurveyLinkService],
) -> LinkRead:
    """Email the link's url to its assigned subject; the link is returned with ``emailed_at`` set."""
    return await survey_link_service.send_email(core_session, project_id, survey_id, link_id)


router = Router(
    path="",
    route_handlers=[list_links, get_url, create_link, update_link, delete_link, send_email],
    guards=[require_permission],
    tags=["Survey links"],
)
