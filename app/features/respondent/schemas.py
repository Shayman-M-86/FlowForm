"""Respondent contracts: a link's metadata, the published survey document and
the survey access token resolution issues; the public survey catalogue; and
submission sessions and their snapshots.

Link credentials and subject contact details are never echoed in responses.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Row

from app.capabilities.survey_access.tokens import AccessToken
from app.capabilities.survey_invitations.tokens import InvitationToken
from app.models.orm import ProjectSubject
from app.models.schema.enums import SurveyLinkAssignmentSource, SurveyLinkType, SurveyVisibility
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.validation.submissions import (
    MAX_TOKEN_BYTES,
    RevisionText,
    SubmissionModel,
    SubmissionSnapshot,
    revision_value,
)
from app.models.schema.types import (
    ProjectId,
    Slug,
    SubjectId,
    SurveyId,
    SurveyLinkId,
    SurveyLinkName,
    SurveyTitle,
    SurveyVersionId,
    Timestamp,
)


class ResolveLinkRequest(BaseModel):
    """The invitation from the link's url fragment."""

    model_config = ConfigDict(extra="forbid")

    invitation: InvitationToken


class LinkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyLinkId
    survey_id: SurveyId
    name: SurveyLinkName
    is_active: bool
    link_type: SurveyLinkType
    assignment_source: SurveyLinkAssignmentSource
    assigned_subject_id: SubjectId | None
    expires_at: Timestamp | None
    used_at: Timestamp | None
    emailed_at: Timestamp | None
    created_at: Timestamp


class SurveyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyId
    project_id: ProjectId
    title: SurveyTitle
    visibility: SurveyVisibility
    public_slug: Slug | None
    created_at: Timestamp
    updated_at: Timestamp


class PublishedVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version_id: SurveyVersionId = Field(validation_alias="id")
    content: SurveyContent


class SurveyAccessRead(BaseModel):
    """The survey access token submission start takes, and when it expires
    (seconds since the epoch)."""

    token: str
    expires_at: int


class ResolvePublicSurveyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_slug: Slug


class ResolvedSurvey(BaseModel):
    survey: SurveyRead
    published_version: PublishedVersionRead
    access: SurveyAccessRead


class ResolvedLink(ResolvedSurvey):
    link: LinkRead


class PublicSurveyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyId
    title: SurveyTitle
    public_slug: Slug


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


@dataclass(frozen=True, slots=True)
class Recognition:
    """A live browser token in the entry's project, and the subject it names."""

    token_hash: str
    subject: ProjectSubject
    # The subject's canonical subject when it is an alias.
    canonical: ProjectSubject | None


@dataclass(frozen=True, slots=True)
class Identity:
    """The account and browser identity with_identity adds to an entry's read."""

    account_subject: ProjectSubject | None
    recognition: Recognition | None


def identity_of(row: Row) -> Identity:
    """The identity columns of a row read through with_identity."""
    recognition = Recognition(row.token_hash, row.subject, row.canonical) if row.token_hash is not None else None
    return Identity(row.account_subject, recognition)
