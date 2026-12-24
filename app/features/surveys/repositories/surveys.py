"""Project-scoped surveys and their published version numbers."""

from asyncpg import Connection

from app.database.integrity import constraint_errors
from app.features.surveys.errors import SurveyHasSubmissionsError, SurveySlugConflictError, SurveyVisibilitySlugError
from app.features.surveys.schemas import CreateSurveyRequest, SurveyResponse, UpdateSurveyRequest
from app.helpers import require
from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, SurveyId, UserId
from app.repositories.permissions import SURVEY_PERMISSIONS

SURVEY_CONSTRAINTS = {
    "ck_surveys_visibility": SurveyVisibilitySlugError,
    "uq_surveys_public_slug": SurveySlugConflictError,
    "fk_submission_sessions_survey_same_project": SurveyHasSubmissionsError,
    "fk_submission_sessions_version_same_survey": SurveyHasSubmissionsError,
    "fk_submission_sessions_key_version_same_survey": SurveyHasSubmissionsError,
}


_COLUMNS = """
    id, project_id, title, visibility, public_slug, default_response_store_id,
    created_by_user_id, created_at, updated_at,
    (SELECT version_number FROM survey_versions WHERE id = surveys.published_version_id) AS published_version_number
"""
_SURVEYS = "SELECT " + _COLUMNS + " FROM surveys WHERE project_id = $1"  # noqa: S608 - fixed column list
_LIST_SURVEYS = _SURVEYS + " ORDER BY created_at DESC, id DESC"


async def list_surveys(conn: Connection, project_id: ProjectId) -> list[SurveyResponse]:
    return [SurveyResponse(**row) for row in await conn.fetch(_LIST_SURVEYS, project_id)]


_GET_SURVEY = _SURVEYS + " AND id = $2"


async def get_survey(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> SurveyResponse | None:
    row = await conn.fetchrow(_GET_SURVEY, project_id, survey_id)
    return None if row is None else SurveyResponse(**row)


_CREATE_SURVEY = (
    """
    INSERT INTO surveys (project_id, title, visibility, public_slug, created_by_user_id, default_response_store_id)
    VALUES ($1, $2, $3, $4, $5, (
        SELECT id FROM response_stores WHERE project_id = $1 AND store_type = 'platform_postgres' AND is_active
        ORDER BY id LIMIT 1
    )) RETURNING
"""  # noqa: S608 - fixed RETURNING columns
    + _COLUMNS
)


async def create_survey(conn: Connection, user_id: UserId, project_id: ProjectId, data: CreateSurveyRequest) -> SurveyResponse:
    with constraint_errors(SURVEY_CONSTRAINTS):
        row = await conn.fetchrow(_CREATE_SURVEY, project_id, data.title, data.visibility, data.public_slug, user_id)
    row = require(row, RuntimeError)
    return SurveyResponse(**row)


# Only public_slug accepts an explicit null. Keep omitted values from the current row.
_UPDATE_SURVEY = (
    """
    UPDATE surveys SET title = coalesce($3, title), visibility = coalesce($4, visibility),
        public_slug = CASE WHEN $5 THEN $6 ELSE public_slug END, updated_at = now()
    WHERE project_id = $1 AND id = $2 RETURNING
"""  # noqa: S608 - fixed RETURNING columns
    + _COLUMNS
)


async def update_survey(conn: Connection, project_id: ProjectId, survey_id: SurveyId, data: UpdateSurveyRequest) -> SurveyResponse | None:
    with constraint_errors(SURVEY_CONSTRAINTS):
        row = await conn.fetchrow(
            _UPDATE_SURVEY, project_id, survey_id, data.title, data.visibility, "public_slug" in data.model_fields_set, data.public_slug
        )
    return None if row is None else SurveyResponse(**row)


_DELETE_SURVEY = "DELETE FROM surveys WHERE project_id = $1 AND id = $2 RETURNING id"


async def delete_survey(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> bool:
    with constraint_errors(SURVEY_CONSTRAINTS):
        return await conn.fetchval(_DELETE_SURVEY, project_id, survey_id) is not None


_GET_SURVEY_PERMISSIONS = SURVEY_PERMISSIONS + " ORDER BY p.name"


async def get_survey_permissions(conn: Connection, user_id: UserId, project_id: ProjectId, survey_id: SurveyId) -> list[PermissionName]:
    return [row[0] for row in await conn.fetch(_GET_SURVEY_PERMISSIONS, user_id, project_id, survey_id)]
