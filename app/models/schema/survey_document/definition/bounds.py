"""Bounds an answer spec may set: on a number, a date, a text's length, a
selection's size or a matching's pairs. Each refuses a lower end above its upper."""

from datetime import date
from typing import Self

from pydantic import StrictBool, model_validator

from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.types import AnswerInteger, AnswerLength, AnswerNumber, CalendarDate


def ordered[T: (float, date)](low: T | None, high: T | None, message: str) -> None:
    """Refuse bounds whose lower end exceeds the upper."""
    if low is not None and high is not None and low > high:
        raise ValueError(message)


class NumericAnswerBounds(DataModel):
    """Inclusive numeric bounds."""

    min: AnswerInteger | AnswerNumber | None = None
    max: AnswerInteger | AnswerNumber | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.min, self.max, "min must not exceed max")
        return self


class TextAnswerBounds(DataModel):
    """String length bounds."""

    minLength: AnswerLength | None = None
    maxLength: AnswerLength | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.minLength, self.maxLength, "minLength must not exceed maxLength")
        return self


class SelectionAnswerBounds(DataModel):
    """Bounds on the number of selected options."""

    minSelections: AnswerLength | None = None
    maxSelections: AnswerLength | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.minSelections, self.maxSelections, "minSelections must not exceed maxSelections")
        return self


class MatchingAnswerBounds(DataModel):
    """Bounds on the number of pairs, and whether a match may answer more than
    one prompt. Each prompt is matched at most once regardless."""

    minPairs: AnswerLength | None = None
    maxPairs: AnswerLength | None = None
    distinctMatches: StrictBool | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.minPairs, self.maxPairs, "minPairs must not exceed maxPairs")
        return self


class DateAnswerBounds(DataModel):
    """Inclusive calendar-date bounds."""

    min: CalendarDate | None = None
    max: CalendarDate | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.min, self.max, "min must not exceed max")
        return self
