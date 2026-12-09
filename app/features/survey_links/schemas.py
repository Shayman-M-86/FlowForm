"""Contracts owned by the survey links feature. A link is read without its
credential; its ``url``, the respondent address that carries its signed
invitation, is read on its own."""

from datetime import UTC, datetime
from typing import Annotated, ClassVar

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict

from app.models.schema.enums import SurveyLinkAssignmentSource, SurveyLinkType
from app.models.schema.patch import PatchRequest
from app.models.schema.types import Email, SubjectId, SurveyLinkId, SurveyLinkName, Timestamp


def in_future(moment: datetime) -> datetime:
    if moment <= datetime.now(UTC):
        raise ValueError("must be in the future")
    return moment


type Expiry = Annotated[AwareDatetime, AfterValidator(in_future)]


class CreateLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SurveyLinkName
    link_type: SurveyLinkType = "general"
    assignment_source: SurveyLinkAssignmentSource = "manual"
    assigned_subject_id: SubjectId | None = None
    expires_at: Expiry | None = None


class UpdateLinkRequest(PatchRequest):
    clearable: ClassVar[frozenset[str]] = frozenset({"assigned_subject_id", "expires_at"})

    name: SurveyLinkName | None = None
    is_active: bool | None = None
    link_type: SurveyLinkType | None = None
    assignment_source: SurveyLinkAssignmentSource | None = None
    assigned_subject_id: SubjectId | None = None
    expires_at: Expiry | None = None


class LinkRead(BaseModel):
    id: SurveyLinkId
    name: SurveyLinkName
    is_active: bool
    link_type: SurveyLinkType
    assignment_source: SurveyLinkAssignmentSource
    assigned_subject_id: SubjectId | None
    assigned_subject_email: Email | None
    expires_at: Timestamp | None
    used_at: Timestamp | None
    emailed_at: Timestamp | None
    created_at: Timestamp


class LinkUrlRead(BaseModel):
    """The link's respondent address: its signed invitation and the survey's
    welcome page. Given only when asked for."""

    url: str
