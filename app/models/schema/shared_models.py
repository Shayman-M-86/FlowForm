"""Models more than one feature or capability returns, accepts or extends."""

from typing import Annotated

import msgspec
from msgspec import Meta
from pydantic import BaseModel, ConfigDict, Field

from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.limits import MAX_FIELDS
from app.models.schema.survey_document.answers import Answer
from app.models.schema.types import DocumentRevision, SurveyVersionId, SurveyVersionNumber, Timestamp

# Snapshot revisions travel as canonical decimal text and are stored as BIGINT.
REVISION_PATTERN = r"^[1-9][0-9]{0,18}$"
RevisionText = Annotated[str, Field(pattern=REVISION_PATTERN), Meta(pattern=REVISION_PATTERN)]


class VersionResponse(msgspec.Struct):
    """A survey version as drafting and publishing both return it."""

    id: SurveyVersionId
    version_number: SurveyVersionNumber
    revision: DocumentRevision
    status: SurveyVersionStatus
    published_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp


class SubmissionModel(BaseModel):
    """Base for submission requests and credential claims: strict and immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class SubmissionSnapshot(msgspec.Struct, forbid_unknown_fields=True, frozen=True):
    """Complete response data at one revision, without survey-specific checks.
    Omission means unanswered, not preservation of an earlier value.

    The response validator rejects repeated or unknown fields and compares
    answered values with the trusted definitions carried by the submission JWT.
    """

    answers: Annotated[tuple[Answer, ...], Meta(max_length=MAX_FIELDS)]
