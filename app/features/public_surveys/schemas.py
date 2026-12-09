"""Public catalogue metadata, without store or creator identifiers."""

from pydantic import BaseModel, ConfigDict

from app.models.schema.types import Slug, SurveyId, SurveyTitle


class PublicSurveyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyId
    title: SurveyTitle
    public_slug: Slug
