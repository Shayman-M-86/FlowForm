"""Respondent contracts: the survey, its published document and the survey
access token resolution issues; the public survey catalogue; and
submission sessions and their snapshots.

Link credentials and subject contact details are never echoed in responses.
Requests are Pydantic models, except the snapshot save, which extends the
msgspec SubmissionSnapshot; responses are msgspec structs
(``app/models/schema/responses.py``).
"""

from dataclasses import dataclass
from typing import Annotated, Literal

import msgspec
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Row

from app.api.pagination import PageResponse
from app.models.orm import ProjectSubject, Survey
from app.models.schema.limits import MAX_REVISION
from app.models.schema.responses import from_row
from app.models.schema.shared_models import RevisionText, SubmissionModel, SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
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

    invitation: str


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

    access_token: str


class StartSessionResponse(msgspec.Struct, kw_only=True):
    """The session's credentials. The survey document is not repeated: the
    resolution that issued the access token already gave it, and the token
    pins that version."""

    status: Literal["in_progress"] = "in_progress"
    started_at: Timestamp
    expires_at: Timestamp
    subject_code: str
    submission_token: str
    completion_token: str


def revision_value(value: str) -> int:
    """Enforce the submission request's positive signed-64-bit revision bound."""
    revision = int(value)
    if not 0 < revision <= MAX_REVISION:
        raise ValueError("revision is outside the positive signed-64-bit range")
    return revision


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


class SaveSnapshotRequest(SubmissionSnapshot, frozen=True, kw_only=True):
    """A complete snapshot with its credential and revision. msgspec, like the
    snapshot it extends: Meta replaces Field, __post_init__ the field validator."""

    submission_token: str
    revision: RevisionText

    def __post_init__(self) -> None:
        revision_value(self.revision)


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

    @property
    def browser_subject(self) -> ProjectSubject | None:
        """The subject the browser token names, through its alias if it is one."""
        recognized = self.recognition
        return (recognized.canonical or recognized.subject) if recognized is not None else None


def identity_of(row: Row) -> Identity:
    """The identity columns of a row read through with_identity."""
    recognition = Recognition(row.token_hash, row.subject, row.canonical) if row.token_hash is not None else None
    return Identity(row.account_subject, recognition)
