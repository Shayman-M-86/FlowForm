"""Declarative answer types and author-defined bounds.

These models validate the specification itself; the surveys publishing compiler turns
it into the trusted definitions answers are checked against. Bounds sit on the
spec as ``min`` and ``max``: of a number or date, of a text's length, of a
selection's size, or of a matching's pairs. Each refuses ``min`` above ``max``.
``required`` is for the respondent's client only; the server does not check it.
No response data belongs in a specification.
"""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from app.models.schema.survey_document.definition.base import DataModel
from app.models.schema.survey_document.types import AnswerInteger, AnswerLength, AnswerNumber, CalendarDate


class BoundedAnswerSpec[T: (int, float, date)](DataModel):
    """Author-provided bounds, validated once for every bounded spec."""

    min: T | None = None
    max: T | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min must not exceed max")
        return self


class StringAnswerSpec(BoundedAnswerSpec[AnswerLength]):
    """Text value specification, with bounds on its length."""

    type: Literal["string"]
    required: StrictBool


class NumericAnswerSpec(BoundedAnswerSpec[AnswerInteger | AnswerNumber]):
    """Integer or decimal-capable number specification, with inclusive bounds.
    A bool is not a number, and an integer answer is an int, not a float with
    no fraction."""

    type: Literal["integer", "number"]
    required: StrictBool


class BooleanAnswerSpec(DataModel):
    """Boolean value specification."""

    type: Literal["boolean"]
    required: StrictBool


class DateAnswerSpec(BoundedAnswerSpec[CalendarDate]):
    """Calendar date specification, with inclusive bounds: a date, or its
    exact YYYY-MM-DD string."""

    type: Literal["date"]
    required: StrictBool


class ChoiceAnswerSpec(DataModel):
    """Single option key specification."""

    type: Literal["choice"]
    required: StrictBool


class ChoiceSetAnswerSpec(BoundedAnswerSpec[AnswerLength]):
    """Array of option keys specification, with bounds on how many are selected."""

    type: Literal["choice_set"]
    required: StrictBool


class MatchingAnswerSpec(BoundedAnswerSpec[AnswerLength]):
    """Prompt-to-match pairs specification: each pair names one offered prompt
    and one offered match by key. Bounds limit the number of pairs, and
    ``distinctMatches`` stops a match answering more than one prompt. Each
    prompt is matched at most once regardless."""

    type: Literal["matching"]
    required: StrictBool
    distinctMatches: StrictBool | None = None


AnswerSpec = Annotated[
    StringAnswerSpec | NumericAnswerSpec | BooleanAnswerSpec | DateAnswerSpec | ChoiceAnswerSpec | ChoiceSetAnswerSpec | MatchingAnswerSpec,
    Field(discriminator="type", title="AnswerSpec"),
]
