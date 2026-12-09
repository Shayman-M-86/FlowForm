from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.survey_document.validation.submissions import RevisionText, SubmissionSnapshot
from app.models.schema.types import SubjectId, SubmissionSessionId, SurveyVersionId, Timestamp


class SessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SubmissionSessionId
    survey_version_id: SurveyVersionId
    project_subject_id: SubjectId | None
    session_status: SubmissionSessionStatus
    started_at: Timestamp
    completed_at: Timestamp | None
    completion_revision: RevisionText | None
    expires_at: Timestamp

    @field_validator("completion_revision", mode="before")
    @classmethod
    def revision_text(cls, value: int | None) -> str | None:
        return None if value is None else str(value)


class ResponseRead(BaseModel):
    session: SessionRead
    revision: RevisionText | None
    snapshot: SubmissionSnapshot | None


class ExportResultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["csv", "json"] = "csv"
    include_decrypted_answer_values: bool = False
    session_ids: Annotated[list[SubmissionSessionId], Field(max_length=10000)] | None = None


@dataclass(frozen=True)
class ResultsExport:
    body: str
    media_type: str
    filename: str
