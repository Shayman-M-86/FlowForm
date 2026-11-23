from pydantic import BaseModel

from app.models.schema.types import DatabaseId


class SurveyRead(BaseModel):
    id: DatabaseId
    project_id: DatabaseId
