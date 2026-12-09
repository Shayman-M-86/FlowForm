"""Submission protocol limits and complete replacement snapshots.

Answers describe response data independently of a survey. Survey-specific
checking belongs to survey_document/validation/validator.py. Omission means unanswered,
not preservation of an earlier value.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.models.schema.survey_document.response.answers import Answer
from app.models.schema.survey_document.types import MAX_FIELDS as MAX_FIELDS

MAX_TOKEN_BYTES = 262_144
MAX_SNAPSHOT_BYTES = 1_048_576
MAX_REQUEST_BYTES = 2_097_152
MAX_REVISION = 2**63 - 1
RevisionText = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]
Namespace = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]


class SubmissionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class SubmissionSnapshot(SubmissionModel):
    """Complete response data at one revision, without survey-specific checks.

    The response validator rejects repeated or unknown fields and compares
    answered values with the trusted definitions carried by the submission JWT.
    """

    answers: tuple[Answer, ...] = Field(max_length=MAX_FIELDS)


def revision_value(value: str) -> int:
    revision = int(value)
    if not 0 < revision <= MAX_REVISION:
        raise ValueError("revision is outside the positive signed-64-bit range")
    return revision
