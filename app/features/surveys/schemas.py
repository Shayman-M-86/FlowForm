"""Contracts owned by the surveys feature.

A public survey is found by its public slug; private and link-only surveys
have none. A create request is checked on its own; an update against the
survey it merges into. A link is read without its credential; its ``url``,
the respondent address that carries its signed invitation, is read on its own.
Requests are Pydantic models; responses are msgspec structs
(``app/models/schema/responses.py``).
"""

from datetime import UTC, datetime
from typing import Annotated, ClassVar, Self

import msgspec
from annotated_types import Gt
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, StringConstraints, model_validator

from app.models.schema.enums import PermissionName, SurveyLinkAssignmentSource, SurveyLinkType, SurveyVisibility
from app.models.schema.patch import PatchRequest
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_versions import VersionResponse
from app.models.schema.types import (
    DocumentRevision,
    Email,
    ProjectId,
    ResponseStoreId,
    Slug,
    SubjectId,
    SurveyId,
    SurveyLinkId,
    SurveyLinkName,
    SurveyTitle,
    SurveyVersionNumber,
    Timestamp,
    UserId,
)


class CreateSurveyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: SurveyTitle
    visibility: SurveyVisibility = "private"
    public_slug: Slug | None = None

    @model_validator(mode="after")
    def public_exactly_with_slug(self) -> Self:
        if (self.visibility == "public") != (self.public_slug is not None):
            raise ValueError("a public survey needs a public_slug, and only a public survey may have one")
        return self


class UpdateSurveyRequest(PatchRequest):
    """``public_slug: null`` removes the slug, which only a non-public survey may lack."""

    clearable: ClassVar[frozenset[str]] = frozenset({"public_slug"})

    title: SurveyTitle | None = None
    visibility: SurveyVisibility | None = None
    public_slug: Slug | None = None


class SurveyResponse(msgspec.Struct):
    """``published_version_number`` addresses the published version the way the
    version routes do."""

    id: Annotated[SurveyId, Gt(0)]
    project_id: Annotated[ProjectId, Gt(0)]
    title: SurveyTitle
    visibility: SurveyVisibility
    public_slug: Slug | None
    default_response_store_id: ResponseStoreId | None
    published_version_number: SurveyVersionNumber | None
    created_by_user_id: UserId | None
    created_at: Timestamp
    updated_at: Timestamp


class SurveyPermissionsResponse(msgspec.Struct):
    permissions: list[PermissionName]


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


class VersionDetailResponse(VersionResponse):
    content: SurveyContent | None


def in_future(moment: datetime) -> datetime:
    if moment <= datetime.now(UTC):
        raise ValueError("must be in the future")
    return moment


type Expiry = Annotated[AwareDatetime, AfterValidator(in_future)]


class CreateLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SurveyLinkName
    link_type: SurveyLinkType = "general"
    assignment_source: SurveyLinkAssignmentSource = "manual"
    assigned_subject_id: SubjectId | None = None
    expires_at: Expiry | None = None


class UpdateLinkRequest(PatchRequest):
    clearable: ClassVar[frozenset[str]] = frozenset({"assigned_subject_id", "expires_at"})

    name: SurveyLinkName | None = None
    is_active: bool | None = None
    link_type: SurveyLinkType | None = None
    assignment_source: SurveyLinkAssignmentSource | None = None
    assigned_subject_id: SubjectId | None = None
    expires_at: Expiry | None = None


class LinkResponse(msgspec.Struct):
    id: SurveyLinkId
    name: SurveyLinkName
    is_active: bool
    link_type: SurveyLinkType
    assignment_source: SurveyLinkAssignmentSource
    assigned_subject_id: SubjectId | None
    assigned_subject_email: Email | None
    expires_at: Timestamp | None
    used_at: Timestamp | None
    emailed_at: Timestamp | None
    created_at: Timestamp


class LinkUrlResponse(msgspec.Struct):
    """The link's respondent address: its signed invitation and the survey's
    welcome page. Given only when asked for."""

    url: str


class AIImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class AIImportResponse(msgspec.Struct):
    content: SurveyContent
