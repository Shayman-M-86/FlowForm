"""Value types of the survey document: its identities, texts, answers and conditions.

Like ``app/models/schema/types.py``, each is a plain type with Pydantic
constraints attached through ``Annotated``; they hold only where a model
validates. The stable identities (fields, options, matching prompts and
targets) are UUIDs the authoring client assigns, so a field keeps its identity
while it is renamed or moved; readable ids are for people and may change.
"""

from datetime import date
from typing import Annotated, NewType
from uuid import UUID

from annotated_types import Len, MaxLen
from pydantic import BeforeValidator, Field, StrictBool, StrictFloat, StrictInt, StringConstraints

from app.models.schema.limits import LONG_TEXT

# Survey-document limits.
LONG_STRING_MAX = 10_000
COLLECTION_MAX = 100
MAX_SAFE_INTEGER = 2**53 - 1
SURVEY_BLOCKS_MAX = 1_000
READABLE_ID_MAX = 128
PROMPT_MAX = 1_000
TITLE_MAX = 200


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
SurveyFieldUuid = NewType("SurveyFieldUuid", UUID)
ChoiceOptionUuid = NewType("ChoiceOptionUuid", UUID)
MatchingPromptUuid = NewType("MatchingPromptUuid", UUID)
MatchingMatchUuid = NewType("MatchingMatchUuid", UUID)
type ReadableId = Annotated[str, trimmed(READABLE_ID_MAX)]
type OutcomeId = ReadableId

# Collections, written Annotated[list[X], LIMITED_LIST] where used: Litestar's
# OpenAPI generation cannot resolve a generic type alias such as List[T].
LIMITED_LIST = MaxLen(COLLECTION_MAX)
SURVEY_BLOCKS = MaxLen(SURVEY_BLOCKS_MAX)
CONDITION_LIST = Len(1, COLLECTION_MAX)

# Texts
type LongString = Annotated[str, StringConstraints(max_length=LONG_STRING_MAX)]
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

# Answers
type AnswerInteger = StrictInt
type AnswerNumber = Annotated[StrictFloat, Field(allow_inf_nan=False)]
type AnswerLength = Annotated[StrictInt, Field(ge=0)]
type NumericValue = AnswerInteger | AnswerNumber
type CalendarDate = Annotated[date, BeforeValidator(parse_calendar_date)]
type ChoiceValues = Annotated[list[ChoiceOptionUuid], Field(max_length=COLLECTION_MAX)]

# Conditions
type ConditionScalar = LongString | AnswerInteger | AnswerNumber | StrictBool | CalendarDate
type ConditionText = LongString
type OrderedConditionValue = AnswerInteger | AnswerNumber | CalendarDate
