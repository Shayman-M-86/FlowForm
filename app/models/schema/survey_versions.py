"""A survey version as drafting and publishing both return it."""

from pydantic import BaseModel, ConfigDict

from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.types import DocumentRevision, SurveyVersionId, SurveyVersionNumber, Timestamp


class VersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyVersionId
    version_number: SurveyVersionNumber
    revision: DocumentRevision
    status: SurveyVersionStatus
    published_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp
