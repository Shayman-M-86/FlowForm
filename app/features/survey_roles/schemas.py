"""Contracts owned by the survey roles feature."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from app.models.schema.enums import SurveyPermission
from app.models.schema.patch import PatchRequest
from app.models.schema.types import ProjectId, RoleDescription, RoleName, SurveyRoleId, Timestamp


class CreateSurveyRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RoleName
    description: RoleDescription | None = None
    permissions: frozenset[SurveyPermission] = frozenset()


class UpdateSurveyRoleRequest(PatchRequest):
    """``permissions`` replaces the role's whole permission set."""

    clearable: ClassVar[frozenset[str]] = frozenset({"description"})

    name: RoleName | None = None
    description: RoleDescription | None = None
    permissions: frozenset[SurveyPermission] | None = None


class SurveyRoleRead(BaseModel):
    id: SurveyRoleId
    project_id: ProjectId
    name: RoleName
    description: RoleDescription | None
    permissions: list[SurveyPermission]
    created_at: Timestamp
