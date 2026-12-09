"""Respondent contracts: the survey, its published document and the survey
access token resolution issues; the public survey catalogue; and
submission sessions and their snapshots.

Link credentials and subject contact details are never echoed in responses.
Requests are Pydantic models; responses are msgspec structs
(``app/models/schema/responses.py``).
"""

from dataclasses import dataclass
from typing import Annotated, Literal

import msgspec
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Row

from app.api.pagination import PageResponse
from app.capabilities.survey_access.tokens import AccessToken
from app.capabilities.survey_invitations.tokens import InvitationToken
from app.models.orm import ProjectSubject, Survey
from app.models.schema.responses import from_row
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.validation.submissions import (
    MAX_TOKEN_BYTES,
    RevisionText,
    SubmissionModel,
    SubmissionSnapshot,
    revision_value,
)
from app.models.schema.types import (
    Slug,
    SurveyId,
    SurveyTitle,
    SurveyVersionId,
    Timestamp,
)


class ResolveLinkRequest(BaseModel):
    """The invitation from the link's url fragment."""

    model_config = ConfigDict(extra="forbid")

    invitation: InvitationToken


class RespondentSurvey(msgspec.Struct):
    id: SurveyId
    title: SurveyTitle


class PublishedVersion(msgspec.Struct):
    version_id: SurveyVersionId
    content: SurveyContent


class SurveyAccessToken(msgspec.Struct):
    """The survey access token submission start takes, and when it expires."""

    token: str
    expires_at: Timestamp


class ResolvePublicSurveyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_slug: Slug


class ResolvedSurveyResponse(msgspec.Struct):
    survey: RespondentSurvey
    published_version: PublishedVersion
    access: SurveyAccessToken


def survey_resolution(survey: Survey, published: PublishedVersion, access: SurveyAccessToken) -> ResolvedSurveyResponse:
    return ResolvedSurveyResponse(survey=from_row(RespondentSurvey, survey), published_version=published, access=access)


class PublicSurvey(msgspec.Struct):
    id: SurveyId
    title: SurveyTitle
    public_slug: Slug


class PublicSurveyPageResponse(PageResponse):
    items: list[PublicSurvey]


class StartSessionRequest(SubmissionModel):
    """The survey access token a respondent resolution issued."""

    access_token: AccessToken


class StartSessionResponse(msgspec.Struct, kw_only=True):
    """The session's credentials. The survey document is not repeated: the
    resolution that issued the access token already gave it, and the token
    pins that version."""

    status: Literal["in_progress"] = "in_progress"
    started_at: Timestamp
    expires_at: Timestamp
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


class CompleteSessionResponse(msgspec.Struct, kw_only=True):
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


class SavedSnapshotResponse(msgspec.Struct):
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
