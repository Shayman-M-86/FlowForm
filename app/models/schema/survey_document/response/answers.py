"""The answers given to a survey. Each names its field by UUID and is either
answered with a value or cleared. Survey-specific requirements belong to the
trusted criteria in validation/definitions.py, never to the answer."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.models.schema.survey_document.base import AnswerModel
from app.models.schema.survey_document.response.values import AnswerValue


class AnsweredAnswer(AnswerModel):
    field_uuid: UUID
    state: Literal["answered"]
    answer_value: AnswerValue


class ClearedAnswer(AnswerModel):
    field_uuid: UUID
    state: Literal["cleared"]


Answer = Annotated[AnsweredAnswer | ClearedAnswer, Field(discriminator="state", title="Answer")]
