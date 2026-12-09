"""Contracts owned by the subjects feature. ``enrolled_at`` is set while the
subject is a participant; ``canonical_subject_id`` when it has been merged into
another subject as an alias; ``user_id`` when it is linked to an account. A
participant is a subject enrolled in the project; its ``id`` is the subject's."""

from typing import ClassVar

import msgspec
from pydantic import BaseModel, ConfigDict, Field

from app.api.pagination import PageResponse
from app.models.schema.patch import PatchRequest
from app.models.schema.types import Email, SubjectCode, SubjectId, SubjectName, Timestamp, UserId


class UpdateSubjectRequest(PatchRequest):
    clearable: ClassVar[frozenset[str]] = frozenset({"name", "contact_email"})

    subject_code: SubjectCode | None = None
    name: SubjectName | None = None
    contact_email: Email | None = None


class SubjectResponse(msgspec.Struct):
    id: SubjectId
    subject_code: SubjectCode
    name: SubjectName | None
    contact_email: Email | None
    user_id: UserId | None
    enrolled_at: Timestamp | None
    canonical_subject_id: SubjectId | None
    created_at: Timestamp


class SubjectPageResponse(PageResponse):
    items: list[SubjectResponse]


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


class ParticipantResponse(msgspec.Struct):
    id: SubjectId
    subject_code: SubjectCode
    name: SubjectName | None
    email: Email | None
    enrolled_at: Timestamp
    created_at: Timestamp


class ParticipantPageResponse(PageResponse):
    items: list[ParticipantResponse]
