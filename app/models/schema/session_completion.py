"""Only the session and linkage material needed to complete an attempt."""

from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.recovery import LocatorMaterial
from app.models.schema.types import SurveyLinkId, Timestamp


class Completion(LocatorMaterial, frozen=True):
    link_id: SurveyLinkId | None
    session_status: SubmissionSessionStatus
    completion_revision: int | None
    completed_at: Timestamp | None
    started_at: Timestamp
    expires_at: Timestamp
