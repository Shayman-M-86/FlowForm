"""Contracts owned by the account feature: Pydantic requests, msgspec responses
(``app/models/schema/responses.py``)."""

from typing import Annotated

import msgspec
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


class ProfileResponse(msgspec.Struct):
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


class PasswordChangeTicketResponse(msgspec.Struct):
    """A single-use link to Auth0's hosted password-change page."""

    ticket_url: str


class EmailVerificationResponse(msgspec.Struct):
    email_verified: bool


class ProvisionUserRequest(BaseModel):
    """The Auth0 user signing in, as the Post-Login Action reports it."""

    auth0_user_id: Auth0UserId
    email: Email
    email_verified: bool
    display_name: DisplayName | None = None


class ProvisionedUserResponse(msgspec.Struct):
    user_id: UserId


class MyInvitationResponse(msgspec.Struct):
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


class InvitationPreviewResponse(msgspec.Struct):
    """What the holder of an emailed token may see before signing in."""

    email: Email
    project_name: ProjectName
    invited_by_name: DisplayName | None
    status: ProjectInvitationStatus
    expires_at: Timestamp | None


class MembershipResponse(msgspec.Struct):
    """The membership an accepted invitation created."""

    id: MembershipId
    project_id: ProjectId
    role_id: ProjectRoleId | None
    status: ProjectMemberStatus
    joined_at: Timestamp
