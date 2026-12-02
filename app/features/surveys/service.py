from app.features.surveys.schemas import SurveyRead
from app.models.schema.types import ProjectId, SurveyId


async def get_survey(project_id: ProjectId, survey_id: SurveyId) -> SurveyRead:
    # Bare-bones: no survey table yet. Replace with a repository query.
    return SurveyRead(id=survey_id, project_id=project_id)
