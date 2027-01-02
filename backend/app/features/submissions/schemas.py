from dataclasses import dataclass
from typing import Annotated, Literal

import msgspec
from pydantic import BaseModel, ConfigDict, Field

from app.api.pagination import PageResponse
from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.recovery import SessionMaterial
from app.models.schema.shared_models import RevisionText, SubmissionSnapshot
from app.models.schema.survey_document.types import ReadableId, SurveyFieldKey
from app.models.schema.types import SubjectId, SubmissionSessionId, SurveyLinkId, SurveyVersionNumber, Timestamp

type ExportFields = tuple[tuple[SurveyFieldKey, ReadableId], ...]


class SubmissionSessionSummary(msgspec.Struct):
    """``version_number`` addresses the session's version the way the version
    routes do; ``link_id`` is the link the session started from, if any.
    ``completion_revision`` is text, like every revision the API sends."""

    id: SubmissionSessionId
    version_number: SurveyVersionNumber
    subject_id: SubjectId | None
    link_id: SurveyLinkId | None
    status: SubmissionSessionStatus
    started_at: Timestamp
    completed_at: Timestamp | None
    completion_revision: RevisionText | None
    expires_at: Timestamp


def read_session(record: SessionMaterial) -> SubmissionSessionSummary:
    completion_revision = None if record.completion_revision is None else str(record.completion_revision)
    return SubmissionSessionSummary(
        id=record.id,
        version_number=record.version_number,
        subject_id=record.project_subject_id,
        link_id=record.link_id,
        status=record.session_status,
        started_at=record.started_at,
        completed_at=record.completed_at,
        completion_revision=completion_revision,
        expires_at=record.expires_at,
    )


class SubmissionSessionPageResponse(PageResponse):
    items: list[SubmissionSessionSummary]
    counts: dict[SubmissionSessionStatus, int]
    last_activity: Timestamp | None


class SubmissionResponse(msgspec.Struct):
    session: SubmissionSessionSummary
    revision: RevisionText | None
    snapshot: SubmissionSnapshot | None


class ExportResultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["csv", "json"] = "csv"
    include_decrypted_answer_values: bool = False
    session_ids: Annotated[list[SubmissionSessionId], Field(max_length=10000)] | None = None


@dataclass(frozen=True)
class ResultsExport:
    body: str
    media_type: str
    filename: str
