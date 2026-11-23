from app.features.surveys.schemas import SurveyRead
from app.models.schema.types import DatabaseId


async def get_survey(project_id: DatabaseId, survey_id: DatabaseId) -> SurveyRead:
    # Bare-bones: no survey table yet. Replace with a repository query.
    return SurveyRead(id=survey_id, project_id=project_id)
