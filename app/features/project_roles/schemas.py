"""Contracts owned by the project roles feature."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from app.models.schema.enums import ProjectPermission
from app.models.schema.patch import PatchRequest
from app.models.schema.types import ProjectId, ProjectRoleId, RoleDescription, RoleName, Timestamp


class CreateRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RoleName
    description: RoleDescription | None = None
    permissions: frozenset[ProjectPermission] = frozenset()


class UpdateRoleRequest(PatchRequest):
    """``permissions`` replaces the role's whole permission set."""

    clearable: ClassVar[frozenset[str]] = frozenset({"description"})

    name: RoleName | None = None
    description: RoleDescription | None = None
    permissions: frozenset[ProjectPermission] | None = None


class RoleRead(BaseModel):
    id: ProjectRoleId
    project_id: ProjectId
    name: RoleName
    description: RoleDescription | None
    is_system_role: bool
    permissions: list[ProjectPermission]
    created_at: Timestamp
