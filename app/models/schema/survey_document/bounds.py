"""Bounds an answer spec may set: on a number, a date, a text's length or a
selection's size. Each refuses a lower end above its upper, and checks a value."""

from datetime import date
from typing import Self

from pydantic import model_validator

from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.types import AnswerInteger, AnswerLength, AnswerNumber, CalendarDate


def ordered[T: (float, date)](low: T | None, high: T | None, message: str) -> None:
    """Refuse bounds whose lower end exceeds the upper."""
    if low is not None and high is not None and low > high:
        raise ValueError(message)


def within[T: (float, date)](value: T, low: T | None, high: T | None, too_low: str, too_high: str) -> None:
    if low is not None and value < low:
        raise ValueError(too_low)
    if high is not None and value > high:
        raise ValueError(too_high)


class NumericAnswerBounds(DataModel):
    """Inclusive numeric bounds."""

    min: AnswerInteger | AnswerNumber | None = None
    max: AnswerInteger | AnswerNumber | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.min, self.max, "min must not exceed max")
        return self

    def check(self, value: float) -> None:
        within(value, self.min, self.max, "answer is below min", "answer exceeds max")


class TextAnswerBounds(DataModel):
    """String length bounds."""

    minLength: AnswerLength | None = None
    maxLength: AnswerLength | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.minLength, self.maxLength, "minLength must not exceed maxLength")
        return self

    def check(self, value: str) -> None:
        within(len(value), self.minLength, self.maxLength, "answer is shorter than minLength", "answer is longer than maxLength")


class SelectionAnswerBounds(DataModel):
    """Bounds on the number of selected options."""

    minSelections: AnswerLength | None = None
    maxSelections: AnswerLength | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.minSelections, self.maxSelections, "minSelections must not exceed maxSelections")
        return self

    def check(self, selected: list) -> None:
        within(len(selected), self.minSelections, self.maxSelections, "answer has fewer than minSelections", "answer has more than maxSelections")


class DateAnswerBounds(DataModel):
    """Inclusive calendar-date bounds."""

    min: CalendarDate | None = None
    max: CalendarDate | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        ordered(self.min, self.max, "min must not exceed max")
        return self

    def check(self, value: date) -> None:
        within(value, self.min, self.max, "answer is before min", "answer is after max")
