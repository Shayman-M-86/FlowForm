"""Contracts owned by the survey members feature."""

from pydantic import BaseModel, ConfigDict

from app.models.schema.types import DisplayName, Email, MembershipId, SurveyRoleId, Timestamp, UserId


class SetSurveyRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: SurveyRoleId


class SurveyMemberRead(BaseModel):
    """A project member holding a role on the survey in the request path."""

    membership_id: MembershipId
    user_id: UserId
    email: Email
    display_name: DisplayName | None
    role_id: SurveyRoleId
    assigned_at: Timestamp
