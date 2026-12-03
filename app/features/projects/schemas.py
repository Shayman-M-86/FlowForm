"""Contracts owned by the projects feature."""

from typing import Annotated

from annotated_types import Gt
from pydantic import BaseModel, ConfigDict

from app.models.schema.enums import PermissionName
from app.models.schema.patch import PatchRequest
from app.models.schema.types import ProjectId, ProjectName, Slug, Timestamp, UserId


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProjectName
    slug: Slug


class UpdateProjectRequest(PatchRequest):
    name: ProjectName | None = None
    slug: Slug | None = None


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Annotated[ProjectId, Gt(0)]
    name: ProjectName
    slug: Slug
    created_by_user_id: UserId | None
    created_at: Timestamp


class ProjectPermissions(BaseModel):
    permissions: list[PermissionName]
