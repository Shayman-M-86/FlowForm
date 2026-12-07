"""Contracts owned by the account invitations feature."""

from pydantic import BaseModel

from app.models.schema.enums import ProjectInvitationStatus, ProjectMemberStatus
from app.models.schema.types import (
    DisplayName,
    Email,
    InvitationId,
    InvitationMessage,
    MembershipId,
    ProjectId,
    ProjectName,
    ProjectRoleId,
    Timestamp,
    UserId,
)


class MyInvitationRead(BaseModel):
    """A pending invitation addressed to the acting user's email.
    ``invited_by_*`` is null once the inviting user is deleted."""

    id: InvitationId
    project_id: ProjectId
    project_name: ProjectName
    role_id: ProjectRoleId | None
    message: InvitationMessage | None
    invited_by_user_id: UserId | None
    invited_by_name: DisplayName | None
    expires_at: Timestamp | None
    created_at: Timestamp


class InvitationPreview(BaseModel):
    """What the holder of an emailed token may see before signing in."""

    email: Email
    project_name: ProjectName
    invited_by_name: DisplayName | None
    status: ProjectInvitationStatus
    expires_at: Timestamp | None


class MembershipRead(BaseModel):
    """The membership an accepted invitation created."""

    id: MembershipId
    project_id: ProjectId
    role_id: ProjectRoleId | None
    status: ProjectMemberStatus
    joined_at: Timestamp
