"""Contracts owned by the projects feature: Pydantic requests, msgspec responses
(``app/models/schema/responses.py``)."""

from typing import Annotated, ClassVar

import msgspec
from annotated_types import Gt
from pydantic import BaseModel, ConfigDict

from app.models.schema.enums import PermissionName, ProjectMemberStatus, ProjectPermission, SurveyPermission
from app.models.schema.patch import PatchRequest
from app.models.schema.types import (
    DisplayName,
    Email,
    InvitationId,
    InvitationMessage,
    MembershipId,
    ProjectId,
    ProjectName,
    ProjectRoleId,
    RoleDescription,
    RoleName,
    Slug,
    SurveyId,
    SurveyRoleId,
    Timestamp,
    UserId,
)


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProjectName
    slug: Slug


class UpdateProjectRequest(PatchRequest):
    name: ProjectName | None = None
    slug: Slug | None = None


class ProjectResponse(msgspec.Struct):
    id: Annotated[ProjectId, Gt(0)]
    name: ProjectName
    slug: Slug
    created_by_user_id: UserId | None
    created_at: Timestamp


class ProjectPermissionsResponse(msgspec.Struct):
    permissions: list[PermissionName]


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


class RoleResponse(msgspec.Struct):
    id: ProjectRoleId
    project_id: ProjectId
    name: RoleName
    description: RoleDescription | None
    is_system_role: bool
    permissions: list[ProjectPermission]
    created_at: Timestamp


class UpdateMemberRequest(PatchRequest):
    """``role_id: null`` leaves the member without a role."""

    clearable: ClassVar[frozenset[str]] = frozenset({"role_id"})

    role_id: ProjectRoleId | None = None
    status: ProjectMemberStatus | None = None


class MemberResponse(msgspec.Struct):
    """One member of the project in the request path. ``is_owner``: holds the
    Owner role, so the membership cannot be changed or removed."""

    id: MembershipId
    user_id: UserId
    email: Email
    display_name: DisplayName | None
    role_id: ProjectRoleId | None
    is_owner: bool
    status: ProjectMemberStatus
    joined_at: Timestamp


class SendInvitationRequest(BaseModel):
    """``role_id``: the role the invitee joins with; omitted, they join without one."""

    model_config = ConfigDict(extra="forbid")

    email: Email
    role_id: ProjectRoleId | None = None
    message: InvitationMessage | None = None


class InvitationResponse(msgspec.Struct):
    """A pending invitation to the project in the request path.
    ``invited_by_*`` is null once the inviting user is deleted."""

    id: InvitationId
    email: Email
    role_id: ProjectRoleId | None
    message: InvitationMessage | None
    invited_by_user_id: UserId | None
    invited_by_name: DisplayName | None
    created_at: Timestamp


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


class SurveyRoleResponse(msgspec.Struct):
    id: SurveyRoleId
    project_id: ProjectId
    name: RoleName
    description: RoleDescription | None
    permissions: list[SurveyPermission]
    created_at: Timestamp


class SetSurveyRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: SurveyRoleId


class SurveyMemberResponse(msgspec.Struct):
    """A project member holding a role on the survey in the request path."""

    membership_id: MembershipId
    user_id: UserId
    email: Email
    display_name: DisplayName | None
    role_id: SurveyRoleId
    assigned_at: Timestamp


class SurveyAssignmentResponse(msgspec.Struct):
    survey_id: SurveyId
    membership_id: MembershipId
    role_id: SurveyRoleId
