"""What an answer to one field must satisfy, flattened from the field's answer
spec and, for a choice or matching, the identities it offers. Compiled from a
validated survey by the publishing compiler and carried in the signed submission JWT, so
answers never supply their own constraints.

A definition is trusted: it is built only from a validated survey or decoded
from a verified JWT, so it does not check its own rules. Its ``type`` matches
the answer spec's ``type`` and the answer's, and its ``validate`` checks one
answered value of that type against the authored bounds and offered identities.
``min`` and ``max`` bound the value itself for a number or date, and the length
or count for a text, selection or matching. Whether a field is required is the
respondent client's concern, so definitions do not carry it.
"""

from datetime import date

import msgspec

from app.models.schema.survey_document.answers import MatchingValue
from app.models.schema.survey_document.types import ChoiceOptionKey, MatchingMatchKey, MatchingPromptKey, SurveyFieldKey


def _within[T: (float, date)](value: T, low: T | None, high: T | None, too_low: str, too_high: str) -> None:
    """Validate inclusive authored bounds, including one-sided bounds."""
    if low is not None and value < low:
        raise ValueError(too_low)
    if high is not None and value > high:
        raise ValueError(too_high)


class Definition(msgspec.Struct, tag_field="type", array_like=True, forbid_unknown_fields=True, frozen=True, omit_defaults=True, kw_only=True):
    """Fields every definition carries; ``type`` is the tag that selects the
    variant. Encoded positionally (see app/capabilities/encryption/claims.py): the tag, then the fields in
    declaration order, so that order is part of the protocol profile."""

    field_key: SurveyFieldKey


class StringDefinition(Definition, tag="string", frozen=True, kw_only=True):
    min: int | None = None
    max: int | None = None

    def validate(self, value: str) -> None:
        _within(len(value), self.min, self.max, "answer is shorter than min", "answer is longer than max")


class IntegerDefinition(Definition, tag="integer", frozen=True, kw_only=True):
    min: int | float | None = None
    max: int | float | None = None

    def validate(self, value: int) -> None:
        _within(value, self.min, self.max, "answer is below min", "answer is above max")


class NumberDefinition(Definition, tag="number", frozen=True, kw_only=True):
    min: int | float | None = None
    max: int | float | None = None

    def validate(self, value: float) -> None:
        _within(value, self.min, self.max, "answer is below min", "answer is above max")


class BooleanDefinition(Definition, tag="boolean", frozen=True, kw_only=True):
    def validate(self, value: bool) -> None:
        """Any boolean answers a boolean field."""


class DateDefinition(Definition, tag="date", frozen=True, kw_only=True):
    min: date | None = None
    max: date | None = None

    def validate(self, value: date) -> None:
        _within(value, self.min, self.max, "answer is before min", "answer is after max")


class ChoiceDefinition(Definition, tag="choice", frozen=True, kw_only=True):
    allowed_options: frozenset[ChoiceOptionKey]

    def validate(self, value: ChoiceOptionKey) -> None:
        if value not in self.allowed_options:
            raise ValueError("Unknown choice options")


class ChoiceSetDefinition(Definition, tag="choice_set", frozen=True, kw_only=True):
    allowed_options: frozenset[ChoiceOptionKey]
    min: int | None = None
    max: int | None = None

    def validate(self, value: tuple[ChoiceOptionKey, ...]) -> None:
        _within(len(value), self.min, self.max, "answer has fewer selections than min", "answer has more selections than max")
        if not self.allowed_options.issuperset(value):
            raise ValueError("Unknown choice options")


class MatchingDefinition(Definition, tag="matching", frozen=True, kw_only=True):
    allowed_prompts: frozenset[MatchingPromptKey]
    allowed_matches: frozenset[MatchingMatchKey]
    min: int | None = None
    max: int | None = None
    distinct_matches: bool = False

    def validate(self, value: MatchingValue) -> None:
        pairs = value.pairs
        _within(len(pairs), self.min, self.max, "answer has fewer pairs than min", "answer has more pairs than max")
        matches = {pair.match_key for pair in pairs}
        if self.distinct_matches and len(matches) != len(pairs):
            raise ValueError("duplicate matching matches")
        if not self.allowed_prompts.issuperset(pair.prompt_key for pair in pairs):
            raise ValueError("Unknown matching prompts")
        if not self.allowed_matches.issuperset(matches):
            raise ValueError("Unknown matching matches")


type AnswerDefinition = (
    StringDefinition
    | IntegerDefinition
    | NumberDefinition
    | BooleanDefinition
    | DateDefinition
    | ChoiceDefinition
    | ChoiceSetDefinition
    | MatchingDefinition
)
