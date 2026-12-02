from pydantic import BaseModel

from app.models.schema.types import Auth0UserId, DisplayName, Email, UserId


class ProvisionUserRequest(BaseModel):
    """The Auth0 user signing in, as the Post-Login Action reports it."""

    auth0_user_id: Auth0UserId
    email: Email
    email_verified: bool
    display_name: DisplayName | None = None


class ProvisionedUser(BaseModel):
    user_id: UserId
