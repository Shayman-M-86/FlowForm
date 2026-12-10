"""Expiring signed link identities; respondent resolution checks current database state."""

from pydantic import BaseModel, ConfigDict

from app.capabilities.jwt import JWTProfile
from app.capabilities.survey_invitations.errors import InvalidInvitationError
from app.models.schema.enums import SurveyLinkType
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId

class InvitationClaims(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    link_id: SurveyLinkId
    project_id: ProjectId
    survey_id: SurveyId
    link_type: SurveyLinkType
    subject_id: SubjectId | None
    welcome: str


class SurveyInvitations(JWTProfile[InvitationClaims]):
    """Signs link identities with a purpose-specific key; resolution checks live state."""

    lifetime_seconds = 30 * 24 * 60 * 60
    claims = InvitationClaims
    audience = "flowform-survey-entry"
    purpose = "survey_link"
    media_type = "flowform-survey-link+jwt"
    key_context = b"flowform survey link signing v1"
    invalid_error = InvalidInvitationError
