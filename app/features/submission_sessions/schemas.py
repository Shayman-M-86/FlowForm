from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.models.schema.survey_document.validation.submissions import RevisionText, SubmissionModel, revision_value
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import Slug, SurveyLinkToken, SurveyVersionId, Timestamp


class PublicSlugAccess(SubmissionModel):
    type: Literal["public_slug"]
    public_slug: Slug


class LinkTokenAccess(SubmissionModel):
    type: Literal["link_token"]
    token: SurveyLinkToken


class StartSessionRequest(SubmissionModel):
    access: Annotated[PublicSlugAccess | LinkTokenAccess, Field(discriminator="type")]


class StartSessionResponse(SubmissionModel):
    status: Literal["in_progress"] = "in_progress"
    started_at: Timestamp
    expires_at: Timestamp
    survey_version_id: SurveyVersionId
    # Return the pinned document too: publication may change after link resolution.
    survey_content: SurveyContent
    subject_code: str
    submission_token: str
    completion_token: str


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
