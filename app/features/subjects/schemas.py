"""Contracts owned by the subjects feature. ``enrolled_at`` is set while the
subject is a participant; ``canonical_subject_id`` when it has been merged into
another subject as an alias; ``user_id`` when it is linked to an account."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from app.models.schema.patch import PatchRequest
from app.models.schema.types import Email, SubjectCode, SubjectId, SubjectName, Timestamp, UserId


class UpdateSubjectRequest(PatchRequest):
    clearable: ClassVar[frozenset[str]] = frozenset({"name", "contact_email"})

    subject_code: SubjectCode | None = None
    name: SubjectName | None = None
    contact_email: Email | None = None


class SubjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: SubjectId
    subject_code: SubjectCode
    name: SubjectName | None
    contact_email: Email | None
    user_id: UserId | None
    enrolled_at: Timestamp | None
    canonical_subject_id: SubjectId | None
    created_at: Timestamp
