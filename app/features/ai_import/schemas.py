from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.models.schema.survey_document import SurveyContent


class AIImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class AIImportResponse(BaseModel):
    content: SurveyContent
