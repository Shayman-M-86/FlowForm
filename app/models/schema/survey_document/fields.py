"""Answerable fields, selectable options, and input presentation."""

from typing import Annotated, Literal

from pydantic import Field

from app.models.schema.enums import (
    BooleanPresentation,
    DatePresentation,
    MultipleChoicePresentation,
    NumberPresentation,
    RatingPresentation,
    SingleChoicePresentation,
)
from app.models.schema.survey_document.answer_spec import AnswerSpec
from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.conditions import FieldBehaviour
from app.models.schema.survey_document.types import (
    LIMITED_LIST,
    ChoiceOptionLabel,
    ChoiceOptionUuid,
    FieldPrompt,
    InputAffix,
    InputPlaceholder,
    LongString,
    ReadableId,
    SurveyFieldUuid,
)


class ChoiceOption(DataModel):
    """A readable option identifier and its stable machine identity."""

    id: ReadableId
    uuid: ChoiceOptionUuid
    label: ChoiceOptionLabel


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


class MultipleChoiceInteraction(DataModel):
    """Presentation and options for multiple selections."""

    kind: Literal["multiple_choice"]
    presentation: MultipleChoicePresentation | None = None
    options: Annotated[list[ChoiceOption], LIMITED_LIST]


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
    | BooleanInteraction
    | DateInteraction,
    Field(discriminator="kind", title="FieldInteraction"),
]


class SurveyField(DataModel):
    """An answerable field with separate presentation and accepted value data."""

    id: ReadableId
    uuid: SurveyFieldUuid
    prompt: FieldPrompt
    description: LongString | None = None
    interaction: Interaction
    answerSpec: AnswerSpec
    behaviour: FieldBehaviour | None = None
