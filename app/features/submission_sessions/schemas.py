from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.capabilities.survey_access.tokens import AccessToken
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.validation.submissions import RevisionText, SubmissionModel, revision_value
from app.models.schema.types import SurveyVersionId, Timestamp


class StartSessionRequest(SubmissionModel):
    """The survey access token a respondent resolution issued."""

    access_token: AccessToken


class StartSessionResponse(SubmissionModel):
    status: Literal["in_progress"] = "in_progress"
    started_at: Timestamp
    expires_at: Timestamp
    survey_version_id: SurveyVersionId
    # The document of the version access was granted for.
    survey_content: SurveyContent
    subject_code: str
    submission_token: str  # flowcheck: ignore[FF-R5-010] issuing the session's credentials to the respondent is this endpoint's purpose
    completion_token: str  # flowcheck: ignore[FF-R5-010] issuing the session's credentials to the respondent is this endpoint's purpose


class CompleteSessionRequest(SubmissionModel):
    completion_token: Annotated[str, Field(min_length=43, max_length=43, pattern=r"^[a-zA-Z0-9_-]+$")]
    revision: RevisionText

    @field_validator("revision")
    @classmethod
    def bounded_revision(cls, value: str) -> str:
        revision_value(value)
        return value


class CompleteSessionResponse(SubmissionModel):
    status: Literal["completed"] = "completed"
    completed_at: Timestamp
    revision: RevisionText
