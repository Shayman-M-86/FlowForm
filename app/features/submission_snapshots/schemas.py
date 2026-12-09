from typing import Annotated

from pydantic import Field, field_validator

from app.models.schema.survey_document.validation.submissions import (
    MAX_TOKEN_BYTES,
    RevisionText,
    SubmissionModel,
    SubmissionSnapshot,
    revision_value,
)


class SaveSnapshotRequest(SubmissionSnapshot):
    submission_token: Annotated[str, Field(min_length=1, max_length=MAX_TOKEN_BYTES)]
    revision: RevisionText

    @field_validator("revision")
    @classmethod
    def bounded_revision(cls, value: str) -> str:
        revision_value(value)
        return value


class SavedSnapshot(SubmissionModel):
    revision: RevisionText
