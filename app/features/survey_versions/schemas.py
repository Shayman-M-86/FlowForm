"""Contracts owned by the survey versions feature."""

from pydantic import BaseModel, ConfigDict

from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_versions import VersionRead
from app.models.schema.types import DocumentRevision, SurveyVersionNumber


class CreateVersionRequest(BaseModel):
    """``copy_from``: a version number whose content the new draft starts with;
    omitted, the draft starts empty."""

    model_config = ConfigDict(extra="forbid")

    copy_from: SurveyVersionNumber | None = None


class SaveContentRequest(BaseModel):
    """The whole content of a draft, saved over the revision the editor read."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: DocumentRevision
    content: SurveyContent


class VersionDetail(VersionRead):
    content: SurveyContent | None
