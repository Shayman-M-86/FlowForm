"""Versioned submission definitions and complete replacement snapshots.

Definitions are compiled by the issuer; answer values never supply constraints.
Omission means unanswered, not preservation of an earlier value.
"""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.schema.survey_document.answer_spec import AnswerSpec
from app.models.schema.survey_document.answer_value import AnswerValue

MAX_FIELDS = 1_000
MAX_TOKEN_BYTES = 262_144
MAX_SNAPSHOT_BYTES = 1_048_576
MAX_REQUEST_BYTES = 2_097_152
MAX_REVISION = 2**63 - 1
MAX_SAFE_INTEGER = 2**53 - 1
RevisionText = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]
Namespace = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]


class SubmissionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class AnswerDefinition(SubmissionModel):
    field_uuid: UUID
    answer_spec: AnswerSpec
    allowed_options: tuple[UUID, ...] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def supported_definition(self) -> Self:
        if self.answer_spec.type == "object":
            raise ValueError("structured matching is not supported by profile 1")
        choice = self.answer_spec.type in ("choice", "choice_set")
        if choice != (self.allowed_options is not None):
            raise ValueError("choices require an authenticated option list")
        if self.allowed_options is not None and len(set(self.allowed_options)) != len(self.allowed_options):
            raise ValueError("duplicate option identities")
        return self

    def check(self, value: AnswerValue) -> None:
        if type(value) is int and abs(value) > MAX_SAFE_INTEGER:
            raise ValueError("integer answer exceeds the exact JSON range")
        self.answer_spec.check(value)
        if self.allowed_options is None:
            return
        selected = value if isinstance(value, list) else [value]
        identities = [UUID(str(option)) for option in selected]
        if self.answer_spec.type == "choice" and value != str(identities[0]):
            raise ValueError("single choice identifiers must use canonical UUID text")
        if len(set(identities)) != len(identities) or not set(identities).issubset(self.allowed_options):
            raise ValueError("unknown or duplicate choices")


class AnsweredSnapshotAnswer(SubmissionModel):
    field_uuid: UUID
    state: Literal["answered"]
    answer_value: AnswerValue


class ClearedSnapshotAnswer(SubmissionModel):
    field_uuid: UUID
    state: Literal["cleared"]


SnapshotAnswer = Annotated[AnsweredSnapshotAnswer | ClearedSnapshotAnswer, Field(discriminator="state")]


class SubmissionSnapshot(SubmissionModel):
    answers: tuple[SnapshotAnswer, ...] = Field(max_length=MAX_FIELDS)

    @model_validator(mode="after")
    def unique_fields(self) -> Self:
        if len({answer.field_uuid for answer in self.answers}) != len(self.answers):
            raise ValueError("duplicate field identities")
        return self


def revision_value(value: str) -> int:
    revision = int(value)
    if not 0 < revision <= MAX_REVISION:
        raise ValueError("revision is outside the positive signed-64-bit range")
    return revision
