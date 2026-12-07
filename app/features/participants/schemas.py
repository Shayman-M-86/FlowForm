"""Contracts owned by the participants feature. A participant is a subject
enrolled in the project; its ``id`` is the subject's."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.models.schema.patch import PatchRequest
from app.models.schema.types import Email, SubjectCode, SubjectId, SubjectName, Timestamp


class CreateParticipantRequest(BaseModel):
    """``subject_code`` omitted: one is generated."""

    model_config = ConfigDict(extra="forbid")

    email: Email = Field(serialization_alias="contact_email")
    name: SubjectName | None = None
    subject_code: SubjectCode | None = None


class UpdateParticipantRequest(PatchRequest):
    """Dumped ``by_alias``, its keys are the subject's columns."""

    clearable: ClassVar[frozenset[str]] = frozenset({"name"})

    email: Email | None = Field(default=None, serialization_alias="contact_email")
    name: SubjectName | None = None
    subject_code: SubjectCode | None = None


class ParticipantRead(BaseModel):
    id: SubjectId
    subject_code: SubjectCode
    name: SubjectName | None
    email: Email | None
    enrolled_at: Timestamp
    created_at: Timestamp
