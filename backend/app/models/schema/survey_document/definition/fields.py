"""Answerable fields, selectable options, matching items, and input presentation."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from app.models.schema.enums import (
    BooleanPresentation,
    DatePresentation,
    MatchingPresentation,
    MultipleChoicePresentation,
    NumberPresentation,
    RatingPresentation,
    SingleChoicePresentation,
)
from app.models.schema.survey_document.definition.answer_spec import AnswerSpec
from app.models.schema.survey_document.definition.base import DataModel
from app.models.schema.survey_document.definition.conditions import FieldBehaviour
from app.models.schema.survey_document.types import (
    LIMITED_LIST,
    ChoiceOptionLabel,
    FieldKey,
    FieldPrompt,
    InputAffix,
    InputPlaceholder,
    LongString,
    MatchingLabel,
    MatchKey,
    OptionKey,
    PromptKey,
    ReadableId,
)


def distinct(keys: list[int], message: str) -> None:
    """Refuse repeated keys within a field: compiled definitions trust them to be distinct."""
    if len(set(keys)) != len(keys):
        raise ValueError(message)


class ChoiceOption(DataModel):
    """A readable option identifier and its key, unique in its field."""

    id: ReadableId
    key: OptionKey
    label: ChoiceOptionLabel


class MatchingPrompt(DataModel):
    """An item to be matched, with its readable identifier and key, unique in its field."""

    id: ReadableId
    key: PromptKey
    label: MatchingLabel


class MatchingMatch(DataModel):
    """A candidate a prompt can be matched to, with its readable identifier and key, unique in its field."""

    id: ReadableId
    key: MatchKey
    label: MatchingLabel


class TextInteraction(DataModel):
    """Text input presentation."""

    kind: Literal["short_text", "long_text"]
    placeholder: InputPlaceholder | None = None


class NumberInteraction(DataModel):
    """Numeric input presentation."""

    kind: Literal["number"]
    presentation: NumberPresentation | None = None
    prefix: InputAffix | None = None
    suffix: InputAffix | None = None


class RatingInteraction(DataModel):
    """Rating input presentation."""

    kind: Literal["rating"]
    presentation: RatingPresentation | None = None
    prefix: InputAffix | None = None
    suffix: InputAffix | None = None


class SingleChoiceInteraction(DataModel):
    """Presentation and options for a single selection."""

    kind: Literal["single_choice"]
    presentation: SingleChoicePresentation | None = None
    options: Annotated[list[ChoiceOption], LIMITED_LIST]

    @model_validator(mode="after")
    def distinct_options(self) -> Self:
        distinct([option.key for option in self.options], "duplicate option keys")
        return self


class MultipleChoiceInteraction(DataModel):
    """Presentation and options for multiple selections."""

    kind: Literal["multiple_choice"]
    presentation: MultipleChoicePresentation | None = None
    options: Annotated[list[ChoiceOption], LIMITED_LIST]

    @model_validator(mode="after")
    def distinct_options(self) -> Self:
        distinct([option.key for option in self.options], "duplicate option keys")
        return self


class MatchingInteraction(DataModel):
    """Presentation, prompts and candidate matches for pairing prompts with matches."""

    kind: Literal["matching"]
    presentation: MatchingPresentation | None = None
    prompts: Annotated[list[MatchingPrompt], LIMITED_LIST]
    matches: Annotated[list[MatchingMatch], LIMITED_LIST]

    @model_validator(mode="after")
    def distinct_items(self) -> Self:
        distinct([prompt.key for prompt in self.prompts], "duplicate matching keys")
        distinct([match.key for match in self.matches], "duplicate matching keys")
        return self


class BooleanInteraction(DataModel):
    """Boolean input presentation."""

    kind: Literal["boolean"]
    presentation: BooleanPresentation | None = None


class DateInteraction(DataModel):
    """Calendar date input presentation."""

    kind: Literal["date"]
    presentation: DatePresentation | None = None


Interaction = Annotated[
    TextInteraction
    | NumberInteraction
    | RatingInteraction
    | SingleChoiceInteraction
    | MultipleChoiceInteraction
    | MatchingInteraction
    | BooleanInteraction
    | DateInteraction,
    Field(discriminator="kind", title="FieldInteraction"),
]


# The answer spec types each interaction can collect.
ANSWER_TYPES = {
    "short_text": {"string"},
    "long_text": {"string"},
    "number": {"integer", "number"},
    "rating": {"integer", "number"},
    "boolean": {"boolean"},
    "date": {"date"},
    "single_choice": {"choice"},
    "multiple_choice": {"choice_set"},
    "matching": {"matching"},
}


class SurveyField(DataModel):
    """An answerable field with separate presentation and accepted value data.
    Its interaction must be able to collect what its answer spec accepts."""

    id: ReadableId
    key: FieldKey
    prompt: FieldPrompt
    description: LongString | None = None
    interaction: Interaction
    answerSpec: AnswerSpec
    behaviour: FieldBehaviour | None = None

    @model_validator(mode="after")
    def interaction_collects_answer_spec(self) -> Self:
        if self.answerSpec.type not in ANSWER_TYPES[self.interaction.kind]:
            raise ValueError("field interaction and answer specification disagree")
        return self
