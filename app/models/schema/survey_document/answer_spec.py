"""Accepted answer shapes shared by survey fields and answer submissions.

Each spec checks a value against itself (``check``), without asserting where
the spec came from: an answer carries the spec it was given for.
"""

import math
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, TypeAdapter

from app.models.schema.survey_document.answer_value import AnswerValue, MatchingValue
from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.bounds import DateAnswerBounds, NumericAnswerBounds, SelectionAnswerBounds, TextAnswerBounds
from app.models.schema.survey_document.types import ChoiceOptionUuid, parse_calendar_date

OPTION_UUID = TypeAdapter(ChoiceOptionUuid)


def check_option_uuid(value: object) -> None:
    """An option is named by its UUID, never by its readable id. A choice set's
    options arrive already parsed (``ChoiceValues``); a single choice as text."""
    if isinstance(value, UUID):
        return
    if not isinstance(value, str):
        raise ValueError("option identifiers must be UUID strings")
    OPTION_UUID.validate_python(value, strict=False)


class StringAnswerSpec(DataModel):
    """Text value specification."""

    type: Literal["string"]
    required: StrictBool
    constraints: TextAnswerBounds | None = None

    def check(self, value: AnswerValue) -> None:
        if not isinstance(value, str):
            raise ValueError("string answers require a string")
        if self.constraints is not None:
            self.constraints.check(value)


class NumericAnswerSpec(DataModel):
    """Integer or decimal-capable number specification. A bool is not a number,
    and an integer answer is an int, not a float with no fraction."""

    type: Literal["integer", "number"]
    required: StrictBool
    constraints: NumericAnswerBounds | None = None

    def check(self, value: AnswerValue) -> None:
        if (
            not isinstance(value, int | float)
            or isinstance(value, bool)
            or not math.isfinite(value)
            or (self.type == "integer" and type(value) is not int)
        ):
            raise ValueError("answer must match the specified numeric type")
        if self.constraints is not None:
            self.constraints.check(value)


class BooleanAnswerSpec(DataModel):
    """Boolean value specification."""

    type: Literal["boolean"]
    required: StrictBool

    def check(self, value: AnswerValue) -> None:
        if type(value) is not bool:
            raise ValueError("boolean answers require true or false")


class DateAnswerSpec(DataModel):
    """Calendar date specification: a date, or its exact YYYY-MM-DD string."""

    type: Literal["date"]
    required: StrictBool
    constraints: DateAnswerBounds | None = None

    def check(self, value: AnswerValue) -> None:
        parsed = parse_calendar_date(value)
        if self.constraints is not None:
            self.constraints.check(parsed)


class ChoiceAnswerSpec(DataModel):
    """Single option UUID specification."""

    type: Literal["choice"]
    required: StrictBool

    def check(self, value: AnswerValue) -> None:
        check_option_uuid(value)


class ChoiceSetAnswerSpec(DataModel):
    """Array of option UUIDs specification."""

    type: Literal["choice_set"]
    required: StrictBool
    constraints: SelectionAnswerBounds | None = None

    def check(self, value: AnswerValue) -> None:
        if not isinstance(value, list):
            raise ValueError("choice_set answers require an array of option UUIDs")
        for option in value:
            check_option_uuid(option)
        if self.constraints is not None:
            self.constraints.check(value)


class MatchingAnswerSpec(DataModel):
    """The documented structured matching value specification."""

    type: Literal["object"]
    required: StrictBool
    valueType: Literal["matching"]

    def check(self, value: AnswerValue) -> None:
        if not isinstance(value, MatchingValue):
            raise ValueError("matching answers require typed prompt-to-match pairs")


AnswerSpec = Annotated[
    StringAnswerSpec | NumericAnswerSpec | BooleanAnswerSpec | DateAnswerSpec | ChoiceAnswerSpec | ChoiceSetAnswerSpec | MatchingAnswerSpec,
    Field(discriminator="type", title="AnswerSpec"),
]
