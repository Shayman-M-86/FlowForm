"""Respondent contracts: a link's metadata and the published survey document.

Link credentials and subject contact details are never echoed in responses.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.models.schema.enums import SurveyLinkAssignmentSource, SurveyLinkType, SurveyVisibility
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import (
    ProjectId,
    Slug,
    SubjectId,
    SurveyId,
    SurveyLinkId,
    SurveyLinkName,
    SurveyLinkToken,
    SurveyTitle,
    SurveyVersionId,
    Timestamp,
)


class ResolveLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SurveyLinkToken


class LinkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyLinkId
    survey_id: SurveyId
    name: SurveyLinkName
    is_active: bool
    link_type: SurveyLinkType
    assignment_source: SurveyLinkAssignmentSource
    assigned_subject_id: SubjectId | None
    expires_at: Timestamp | None
    used_at: Timestamp | None
    emailed_at: Timestamp | None
    created_at: Timestamp


class SurveyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SurveyId
    project_id: ProjectId
    title: SurveyTitle
    visibility: SurveyVisibility
    public_slug: Slug | None
    created_at: Timestamp
    updated_at: Timestamp


class PublishedVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version_id: SurveyVersionId = Field(validation_alias="id")
    content: SurveyContent


class ResolvedLink(BaseModel):
    link: LinkRead
    survey: SurveyRead
    published_version: PublishedVersionRead
