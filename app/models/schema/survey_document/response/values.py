"""Reusable JSON answer values and structured matching contents."""

from datetime import date
from typing import Annotated

from pydantic import Field, RootModel, StrictBool

from app.models.schema.survey_document.base import AnswerModel
from app.models.schema.survey_document.definition.answer_spec import (
    ChoiceSetAnswerSpec,
    DateAnswerSpec,
    MatchingAnswerSpec,
    NumericAnswerSpec,
    StringAnswerSpec,
)
from app.models.schema.survey_document.types import (
    COLLECTION_MAX,
    CalendarDate,
    ChoiceValues,
    LongString,
    MatchingMatchUuid,
    MatchingPromptUuid,
    NumericValue,
)


def _within[T: (float, date)](value: T, low: T | None, high: T | None, too_low: str, too_high: str) -> None:
    """Validate inclusive authored bounds, including one-sided bounds."""
    if low is not None and value < low:
        raise ValueError(too_low)
    if high is not None and value > high:
        raise ValueError(too_high)


class ResponseString(RootModel[LongString]):
    """Text answer with authored length validation."""

    def validate_against(self, spec: StringAnswerSpec) -> None:
        if (bounds := spec.constraints) is not None:
            _within(len(self.root), bounds.minLength, bounds.maxLength, "answer is shorter than minLength", "answer is longer than maxLength")


class ResponseNumber(RootModel[NumericValue]):
    """Numeric answer with authored type and range validation."""

    def validate_against(self, spec: NumericAnswerSpec) -> None:
        value = self.root
        bounds = spec.constraints

        if spec.type == "integer" and type(value) is not int:
            raise ValueError("Expected an integer")

        if bounds is not None:
            _within(value, bounds.min, bounds.max, "Value is below the minimum", "Value is above the maximum")


class ResponseDate(RootModel[CalendarDate]):
    """Calendar-date answer with authored date validation."""

    def validate_against(self, spec: DateAnswerSpec) -> None:
        if (bounds := spec.constraints) is not None:
            _within(self.root, bounds.min, bounds.max, "answer is before min", "answer is after max")


class MatchingPair(AnswerModel):
    """One prompt-to-match association."""

    prompt_uuid: MatchingPromptUuid
    match_uuid: MatchingMatchUuid


class MatchingValue(AnswerModel):
    """Documented matching answer structure."""

    # Litestar's OpenAPI generator needs collection aliases expanded at this
    # transport boundary; PEP 695 generic aliases are not resolved there.
    pairs: Annotated[list[MatchingPair], Field(max_length=COLLECTION_MAX)]

    def validate_against(self, spec: MatchingAnswerSpec) -> None:
        if len({pair.prompt_uuid for pair in self.pairs}) != len(self.pairs):
            raise ValueError("duplicate matching prompts")

        if (bounds := spec.constraints) is not None:
            _within(len(self.pairs), bounds.minPairs, bounds.maxPairs, "answer has fewer than minPairs", "answer has more than maxPairs")
            if bounds.distinctMatches and len({pair.match_uuid for pair in self.pairs}) != len(self.pairs):
                raise ValueError("duplicate matching matches")





class ResponseChoiceSet(RootModel[ChoiceValues]):
    """Option UUIDs with authored selection-count validation."""

    def validate_against(self, spec: ChoiceSetAnswerSpec) -> None:
        if len(set(self.root)) != len(self.root):
            raise ValueError("duplicate choices")

        if (bounds := spec.constraints) is not None:
            _within(
                len(self.root),
                bounds.minSelections,
                bounds.maxSelections,
                "answer has fewer than minSelections",
                "answer has more than maxSelections",
            )


# No arbitrary dictionaries, recursive JSON, or null answered values.
AnswerValue = Annotated[
    ResponseString | ResponseNumber | StrictBool | ResponseDate | ResponseChoiceSet | MatchingValue,
    Field(title="AnswerValue"),
]
