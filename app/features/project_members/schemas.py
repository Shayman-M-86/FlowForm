"""Contracts owned by the project members feature."""

from typing import ClassVar

from pydantic import BaseModel

from app.models.schema.enums import ProjectMemberStatus
from app.models.schema.patch import PatchRequest
from app.models.schema.types import DisplayName, Email, MembershipId, ProjectRoleId, Timestamp, UserId


class UpdateMemberRequest(PatchRequest):
    """``role_id: null`` leaves the member without a role."""

    clearable: ClassVar[frozenset[str]] = frozenset({"role_id"})

    role_id: ProjectRoleId | None = None
    status: ProjectMemberStatus | None = None


class MemberRead(BaseModel):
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
