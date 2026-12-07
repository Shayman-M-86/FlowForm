"""Contracts owned by the account feature."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict

from app.models.schema.patch import PatchRequest
from app.models.schema.types import DisplayName, Email, UserId, str_cons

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
