"""Contracts owned by the surveys feature.

A public survey is found by its public slug; private and link-only surveys
have none. A create request is checked on its own; an update against the
survey it merges into.
"""

from typing import Annotated, ClassVar, Self

from annotated_types import Gt
from pydantic import BaseModel, ConfigDict, model_validator

from app.models.schema.enums import PermissionName, SurveyVisibility
from app.models.schema.patch import PatchRequest
from app.models.schema.types import ProjectId, ResponseStoreId, Slug, SurveyId, SurveyTitle, SurveyVersionId, Timestamp, UserId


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


class SurveyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Annotated[SurveyId, Gt(0)]
    project_id: Annotated[ProjectId, Gt(0)]
    title: SurveyTitle
    visibility: SurveyVisibility
    public_slug: Slug | None
    default_response_store_id: ResponseStoreId | None
    published_version_id: SurveyVersionId | None
    created_by_user_id: UserId | None
    created_at: Timestamp
    updated_at: Timestamp


class SurveyPermissions(BaseModel):
    permissions: list[PermissionName]
