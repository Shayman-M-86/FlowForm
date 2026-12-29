"""Answer value types with platform limits only, decoded by msgspec.

Each type limits what any survey could accept: text length, safe JSON
integers, finite numbers (msgspec refuses NaN, infinities and out-of-range
numbers), calendar dates as exact YYYY-MM-DD, 16-bit field keys, 8-bit
option, prompt and match keys, and collection sizes.
Survey-specific bounds belong to the trusted definitions.
"""

from datetime import date
from typing import Annotated, Literal

import msgspec
from msgspec import Meta

from app.models.schema.limits import COLLECTION_MAX, MAX_SAFE_INTEGER
from app.models.schema.survey_document.types import FieldKey, LongString, MatchKey, OptionKey, PromptKey

type IntegerValue = Annotated[int, Meta(ge=-MAX_SAFE_INTEGER, le=MAX_SAFE_INTEGER)]
type NumberValue = IntegerValue | float
type ChoiceSetValue = Annotated[tuple[OptionKey, ...], Meta(max_length=COLLECTION_MAX)]


class MatchingPair(msgspec.Struct, forbid_unknown_fields=True, frozen=True):
    """One prompt-to-match association."""

    prompt_key: PromptKey
    match_key: MatchKey


class MatchingValue(msgspec.Struct, forbid_unknown_fields=True, frozen=True):
    """Prompt-to-match pairs. Each prompt is matched at most once."""

    pairs: Annotated[tuple[MatchingPair, ...], Meta(max_length=COLLECTION_MAX)]

    def __post_init__(self) -> None:
        if len({pair.prompt_key for pair in self.pairs}) != len(self.pairs):
            raise ValueError("duplicate matching prompts")


class AnswerBase(msgspec.Struct, tag_field="type", forbid_unknown_fields=True, frozen=True, kw_only=True):
    """Fields every answer carries; ``type`` is the tag that selects the variant."""

    field_key: FieldKey


class AnsweredAnswer(AnswerBase, frozen=True, kw_only=True):
    state: Literal["answered"]


class StringAnswer(AnsweredAnswer, tag="string", frozen=True, kw_only=True):
    answer_value: LongString


class IntegerAnswer(AnsweredAnswer, tag="integer", frozen=True, kw_only=True):
    answer_value: IntegerValue


class NumberAnswer(AnsweredAnswer, tag="number", frozen=True, kw_only=True):
    answer_value: NumberValue


class BooleanAnswer(AnsweredAnswer, tag="boolean", frozen=True, kw_only=True):
    answer_value: bool


class DateAnswer(AnsweredAnswer, tag="date", frozen=True, kw_only=True):
    answer_value: date


class ChoiceAnswer(AnsweredAnswer, tag="choice", frozen=True, kw_only=True):
    answer_value: OptionKey


class ChoiceSetAnswer(AnsweredAnswer, tag="choice_set", frozen=True, kw_only=True):
    answer_value: ChoiceSetValue

    def __post_init__(self) -> None:
        if len(set(self.answer_value)) != len(self.answer_value):
            raise ValueError("duplicate choices")


class MatchingAnswer(AnsweredAnswer, tag="matching", frozen=True, kw_only=True):
    answer_value: MatchingValue


class ClearedAnswer(AnswerBase, tag="cleared", frozen=True, kw_only=True):
    state: Literal["cleared"]


type Answer = (
    StringAnswer | IntegerAnswer | NumberAnswer | BooleanAnswer | DateAnswer | ChoiceAnswer | ChoiceSetAnswer | MatchingAnswer | ClearedAnswer
)
