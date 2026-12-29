from typing import Annotated

from annotated_types import Gt
from pydantic import BaseModel

from app.models.schema.types import ProjectId, SurveyId


class SurveyRead(BaseModel):
    id: Annotated[SurveyId, Gt(0)]
    project_id: Annotated[ProjectId, Gt(0)]
