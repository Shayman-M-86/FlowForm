"""Contracts owned by the project invitations feature."""

from pydantic import BaseModel, ConfigDict

from app.models.schema.types import DisplayName, Email, InvitationId, InvitationMessage, ProjectRoleId, Timestamp, UserId


class SendInvitationRequest(BaseModel):
    """``role_id``: the role the invitee joins with; omitted, they join without one."""

    model_config = ConfigDict(extra="forbid")

    email: Email
    role_id: ProjectRoleId | None = None
    message: InvitationMessage | None = None


class InvitationRead(BaseModel):
    """A pending invitation to the project in the request path.
    ``invited_by_*`` is null once the inviting user is deleted."""

    id: InvitationId
    email: Email
    role_id: ProjectRoleId | None
    message: InvitationMessage | None
    invited_by_user_id: UserId | None
    invited_by_name: DisplayName | None
    created_at: Timestamp
