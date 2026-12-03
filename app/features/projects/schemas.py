"""Contracts owned by the projects feature."""

from typing import Annotated, Self

from annotated_types import Gt
from pydantic import BaseModel, ConfigDict, model_validator

from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, ProjectName, Slug, Timestamp, UserId


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProjectName
    slug: Slug


class UpdateProjectRequest(BaseModel):
    """A partial update: an omitted or null field is unchanged, and at least one
    field must have a value."""

    model_config = ConfigDict(extra="forbid")

    name: ProjectName | None = None
    slug: Slug | None = None

    @model_validator(mode="after")
    def changes_something(self) -> Self:
        if self.name is None and self.slug is None:
            raise ValueError("at least one field is required")
        return self


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Annotated[ProjectId, Gt(0)]
    name: ProjectName
    slug: Slug
    created_by_user_id: UserId | None
    created_at: Timestamp


class ProjectPermissions(BaseModel):
    permissions: list[PermissionName]
