"""Contracts owned by the surveys feature.

A general survey is found by its public slug; link-only surveys
have none. A link is read without its credential; its ``url``,
the respondent address that carries its signed invitation, is read on its own.
Requests are Pydantic models; responses are msgspec structs
(``app/models/schema/responses.py``).
"""

from datetime import UTC, datetime
from typing import Annotated, ClassVar

import msgspec
from annotated_types import Gt
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, StringConstraints

from app.models.schema.enums import PermissionName, SurveyLinkAssignmentSource, SurveyLinkType, SurveyVisibility
from app.models.schema.patch import PatchRequest
from app.models.schema.shared_models import VersionResponse
from app.models.schema.survey_document import SurveyContent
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
    visibility: SurveyVisibility = "link_only"
    public_slug: Slug | None = None


class UpdateSurveyRequest(PatchRequest):
    """``public_slug: null`` clears the slug when switching to link-only access."""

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
    require_authentication: bool = False
    assignment_source: SurveyLinkAssignmentSource = "manual"
    assigned_subject_id: SubjectId | None = None
    expires_at: Expiry | None = None


class UpdateLinkRequest(PatchRequest):
    clearable: ClassVar[frozenset[str]] = frozenset({"assigned_subject_id", "expires_at"})

    name: SurveyLinkName | None = None
    is_active: bool | None = None
    require_authentication: bool | None = None
    assignment_source: SurveyLinkAssignmentSource | None = None
    assigned_subject_id: SubjectId | None = None
    expires_at: Expiry | None = None


class LinkResponse(msgspec.Struct):
    id: SurveyLinkId
    name: SurveyLinkName
    is_active: bool
    link_type: SurveyLinkType
    require_authentication: bool
    assignment_source: SurveyLinkAssignmentSource
    assigned_subject_id: SubjectId | None
    assigned_subject_email: Email | None
    expires_at: Timestamp | None
    completion_count: int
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
