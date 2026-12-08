"""Reusable JSON answer values and structured matching contents."""

from typing import Annotated

from pydantic import Field, StrictBool

from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.types import (
    COLLECTION_MAX,
    AnswerInteger,
    AnswerNumber,
    CalendarDate,
    ChoiceOptionUuid,
    LongString,
    MatchingMatchUuid,
    MatchingPromptUuid,
)


class MatchingPair(DataModel):
    """One prompt-to-match association."""

    prompt_uuid: MatchingPromptUuid
    match_uuid: MatchingMatchUuid


class MatchingValue(DataModel):
    """Documented matching answer structure."""

    # Litestar's OpenAPI generator needs collection aliases expanded at this
    # transport boundary; PEP 695 generic aliases are not resolved there.
    pairs: Annotated[list[MatchingPair], Field(max_length=COLLECTION_MAX)]


ChoiceValues = Annotated[list[ChoiceOptionUuid], Field(max_length=COLLECTION_MAX)]
# No arbitrary dictionaries, recursive JSON, or null answered values.
AnswerValue = Annotated[
    LongString | AnswerInteger | AnswerNumber | StrictBool | CalendarDate | ChoiceValues | MatchingValue,
    Field(title="AnswerValue"),
]
