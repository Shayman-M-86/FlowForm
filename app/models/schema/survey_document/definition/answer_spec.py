"""Declarative answer types and author-defined constraints.

These models validate the specification itself; validator.py compares responses
with it. No response data belongs in a specification.
"""

from typing import Annotated, Literal

from pydantic import Field, StrictBool

from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.definition.bounds import (
    DateAnswerBounds,
    MatchingAnswerBounds,
    NumericAnswerBounds,
    SelectionAnswerBounds,
    TextAnswerBounds,
)


class StringAnswerSpec(DataModel):
    """Text value specification."""

    type: Literal["string"]
    required: StrictBool
    constraints: TextAnswerBounds | None = None


class NumericAnswerSpec(DataModel):
    """Integer or decimal-capable number specification. A bool is not a number,
    and an integer answer is an int, not a float with no fraction."""

    type: Literal["integer", "number"]
    required: StrictBool
    constraints: NumericAnswerBounds | None = None


class BooleanAnswerSpec(DataModel):
    """Boolean value specification."""

    type: Literal["boolean"]
    required: StrictBool


class DateAnswerSpec(DataModel):
    """Calendar date specification: a date, or its exact YYYY-MM-DD string."""

    type: Literal["date"]
    required: StrictBool
    constraints: DateAnswerBounds | None = None


class ChoiceAnswerSpec(DataModel):
    """Single option UUID specification."""

    type: Literal["choice"]
    required: StrictBool


class ChoiceSetAnswerSpec(DataModel):
    """Array of option UUIDs specification."""

    type: Literal["choice_set"]
    required: StrictBool
    constraints: SelectionAnswerBounds | None = None


class MatchingAnswerSpec(DataModel):
    """Prompt-to-match pairs specification: each pair names one offered prompt
    and one offered match by UUID."""

    type: Literal["matching"]
    required: StrictBool
    constraints: MatchingAnswerBounds | None = None


AnswerSpec = Annotated[
    StringAnswerSpec | NumericAnswerSpec | BooleanAnswerSpec | DateAnswerSpec | ChoiceAnswerSpec | ChoiceSetAnswerSpec | MatchingAnswerSpec,
    Field(discriminator="type", title="AnswerSpec"),
]
