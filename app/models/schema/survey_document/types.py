"""Value types of the survey document: its identities, texts, answers and conditions.

Like ``app/models/schema/types.py``, each is a plain type with Pydantic
constraints attached through ``Annotated``; shared key/text aliases carry
both Pydantic and msgspec metadata, enforced by their respective decoders. Keys are small integers the authoring client assigns, so an item
keeps its identity while it is renamed or moved within one survey version;
readable ids are for people. A field's key (16-bit) is unique in its version
and referenced by conditions; an option's, prompt's or match's key (8-bit) is
unique within its field. Keys mean nothing outside their version: a session is
pinned to one version, and the same key in another version is unrelated even
when copied from it. A field's readable id, unique in its version, is the
handle for comparing fields across versions.
"""

from datetime import date
from typing import Annotated, NewType

from annotated_types import Interval, Len, MaxLen
from msgspec import Meta
from pydantic import BeforeValidator, Field, Strict, StrictBool, StrictFloat, StrictInt, StringConstraints

from app.models.schema.limits import (
    COLLECTION_MAX,
    FIELD_KEY_MAX,
    FIELD_KEY_MIN,
    ITEM_KEY_MAX,
    ITEM_KEY_MIN,
    LONG_STRING_MAX,
    LONG_TEXT,
    PROMPT_MAX,
    READABLE_ID_MAX,
    SURVEY_BLOCKS_MAX,
    TITLE_MAX,
)


def trimmed(max_length: int) -> StringConstraints:
    """Required text: surrounding whitespace removed, then 1 to ``max_length`` characters."""
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)


def parse_calendar_date(value: object) -> date:
    """Accept a calendar date or its exact YYYY-MM-DD wire representation."""
    if type(value) is date:
        return value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("calendar dates must use YYYY-MM-DD")


# Identities
SurveyFieldKey = NewType("SurveyFieldKey", int)
ChoiceOptionKey = NewType("ChoiceOptionKey", int)
MatchingPromptKey = NewType("MatchingPromptKey", int)
MatchingMatchKey = NewType("MatchingMatchKey", int)
FIELD_KEY = Interval(ge=FIELD_KEY_MIN, le=FIELD_KEY_MAX)
FIELD_KEY_META = Meta(ge=FIELD_KEY_MIN, le=FIELD_KEY_MAX)
ITEM_KEY = Interval(ge=ITEM_KEY_MIN, le=ITEM_KEY_MAX)
ITEM_KEY_META = Meta(ge=ITEM_KEY_MIN, le=ITEM_KEY_MAX)
type FieldKey = Annotated[SurveyFieldKey, Strict(), FIELD_KEY, FIELD_KEY_META]
type OptionKey = Annotated[ChoiceOptionKey, Strict(), ITEM_KEY, ITEM_KEY_META]
type PromptKey = Annotated[MatchingPromptKey, Strict(), ITEM_KEY, ITEM_KEY_META]
type MatchKey = Annotated[MatchingMatchKey, Strict(), ITEM_KEY, ITEM_KEY_META]
type ReadableId = Annotated[str, trimmed(READABLE_ID_MAX)]
type OutcomeId = ReadableId

# Collections, written Annotated[list[X], LIMITED_LIST] where used: Litestar's
# OpenAPI generation cannot resolve a generic type alias such as List[T].
LIMITED_LIST = MaxLen(COLLECTION_MAX)
SURVEY_BLOCKS = MaxLen(SURVEY_BLOCKS_MAX)
CONDITION_LIST = Len(1, COLLECTION_MAX)

# Texts
type LongString = Annotated[str, StringConstraints(max_length=LONG_STRING_MAX), Meta(max_length=LONG_STRING_MAX)]
type Text = Annotated[str, StringConstraints(max_length=LONG_TEXT)]
type ContentText = Annotated[LongString, StringConstraints(min_length=1, pattern=r"\S")]
type SectionTitle = Annotated[str, trimmed(TITLE_MAX)]
type NoticeTitle = Annotated[str, trimmed(TITLE_MAX)]
type FieldPrompt = Annotated[str, trimmed(PROMPT_MAX)]
type ChoiceOptionLabel = Annotated[str, trimmed(PROMPT_MAX)]
type MatchingLabel = Annotated[str, trimmed(PROMPT_MAX)]
type InputPlaceholder = Annotated[Text, StringConstraints(max_length=200)]
type InputAffix = Annotated[Text, StringConstraints(max_length=128)]
type HeadingLevel = Annotated[StrictInt, Field(ge=1, le=6)]

# Answer-spec bounds (answer values are msgspec types in answers.py)
type AnswerInteger = StrictInt
type AnswerNumber = Annotated[StrictFloat, Field(allow_inf_nan=False)]
type AnswerLength = Annotated[StrictInt, Field(ge=0)]
type CalendarDate = Annotated[date, BeforeValidator(parse_calendar_date)]

# Conditions
type ConditionScalar = LongString | AnswerInteger | AnswerNumber | StrictBool | CalendarDate
type ConditionText = LongString
# A text answer contains a substring; a choice-set answer contains an option.
type ContainsValue = ConditionText | OptionKey
type OrderedConditionValue = AnswerInteger | AnswerNumber | CalendarDate
