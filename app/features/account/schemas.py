"""Contracts owned by the account feature."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict

from app.models.schema.enums import ProjectInvitationStatus, ProjectMemberStatus
from app.models.schema.patch import PatchRequest
from app.models.schema.types import (
    Auth0UserId,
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
    str_cons,
)

# Auth0 database connections allow these characters, 1 to 15 by default and at
# most 128 when configured; Auth0 enforces the connection's own limits.
type Username = Annotated[str, str_cons(128, r"^[A-Za-z0-9_+\-.!#$'^`~@]+$")]
type PictureUrl = Annotated[str, str_cons(2048, r"^https://\S+$")]


class ProfileRead(BaseModel):
    """``email_verified`` is FlowForm's record; ``POST /account/check-verification`` refreshes it from Auth0."""

    id: UserId
    email: Email
    display_name: DisplayName | None
    email_verified: bool


class UpdateProfileRequest(PatchRequest):
    """``display_name`` is kept in FlowForm and Auth0; ``nickname`` and ``picture`` only in Auth0."""

    display_name: DisplayName | None = None
    nickname: DisplayName | None = None
    picture: PictureUrl | None = None


class ChangeEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email


class ChangeUsernameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username


class PasswordChangeTicket(BaseModel):
    """A single-use link to Auth0's hosted password-change page."""

    ticket_url: str


class EmailVerificationRead(BaseModel):
    email_verified: bool


class ProvisionUserRequest(BaseModel):
    """The Auth0 user signing in, as the Post-Login Action reports it."""

    auth0_user_id: Auth0UserId
    email: Email
    email_verified: bool
    display_name: DisplayName | None = None


class ProvisionedUser(BaseModel):
    user_id: UserId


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
