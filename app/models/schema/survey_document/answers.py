"""Reusable answered and cleared data, without HTTP operation metadata."""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from app.models.schema.survey_document.answer_spec import AnswerSpec
from app.models.schema.survey_document.answer_value import AnswerValue
from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.types import LONG_STRING_MAX


class AnsweredAnswer(DataModel):
    """An answered value with its specification."""

    # Preserve the long-form answer ceiling across typed value alternatives.
    model_config = ConfigDict(str_max_length=LONG_STRING_MAX)

    state: Literal["answered"]
    answer_spec: AnswerSpec
    answer_value: AnswerValue

    @model_validator(mode="after")
    def validate_value(self) -> Self:
        self.answer_spec.check(self.answer_value)
        return self


class ClearedAnswer(DataModel):
    """Explicitly cleared answer data with no value."""

    state: Literal["cleared"]
    answer_spec: AnswerSpec | None = None


AnswerData = Annotated[AnsweredAnswer | ClearedAnswer, Field(discriminator="state", title="AnswerData")]
