"""What an answer to one field must satisfy: the field's UUID, its answer spec
and, for a choice, the options it offers, or for a matching, its prompts and
matches. Compiled from a survey's fields and carried in the submission JWT, so
answers never supply their own constraints.

The three shapes keep the rules in the types: only a choice has options, and
only a matching has prompts and matches.
"""

from typing import Annotated, Self
from uuid import UUID

from annotated_types import MaxLen
from pydantic import ConfigDict, Field, model_validator

from app.models.schema.survey_document.base import DataModel
from app.models.schema.survey_document.definition.answer_spec import (
    BooleanAnswerSpec,
    ChoiceAnswerSpec,
    ChoiceSetAnswerSpec,
    DateAnswerSpec,
    MatchingAnswerSpec,
    NumericAnswerSpec,
    StringAnswerSpec,
)
from app.models.schema.survey_document.response.values import MatchingValue, ResponseChoiceSet
from app.models.schema.survey_document.types import COLLECTION_MAX


class ValueDefinition(DataModel):
    """A field answered with a text, number, boolean or date."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    field_uuid: UUID
    answer_spec: Annotated[StringAnswerSpec | NumericAnswerSpec | BooleanAnswerSpec | DateAnswerSpec, Field(discriminator="type")]


class ChoiceDefinition(DataModel):
    """A field answered by choosing among its options, named by UUID."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    field_uuid: UUID
    answer_spec: Annotated[ChoiceAnswerSpec | ChoiceSetAnswerSpec, Field(discriminator="type")]
    allowed_options: Annotated[tuple[UUID, ...], MaxLen(COLLECTION_MAX)]

    @model_validator(mode="after")
    def unique_options(self) -> Self:
        if len(set(self.allowed_options)) != len(self.allowed_options):
            raise ValueError("duplicate option identities")
        return self
    
    def validate_identities(self, value: ResponseChoiceSet) -> None:
        if not set(value.root).issubset(self.allowed_options):
            raise ValueError("Unknown choice options")


class MatchingDefinition(DataModel):
    """A field answered by pairing its prompts with its matches, each named by UUID."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    field_uuid: UUID
    answer_spec: MatchingAnswerSpec
    allowed_prompts: Annotated[tuple[UUID, ...], MaxLen(COLLECTION_MAX)]
    allowed_matches: Annotated[tuple[UUID, ...], MaxLen(COLLECTION_MAX)]

    @model_validator(mode="after")
    def unique_items(self) -> Self:
        if len(set(self.allowed_prompts)) != len(self.allowed_prompts) or len(set(self.allowed_matches)) != len(self.allowed_matches):
            raise ValueError("duplicate matching identities")
        return self
    
    def validate_identities(self, value: MatchingValue) -> None:
        prompts = {pair.prompt_uuid for pair in value.pairs}
        matches = {pair.match_uuid for pair in value.pairs}

        if not prompts.issubset(self.allowed_prompts):
            raise ValueError("Unknown matching prompts")

        if not matches.issubset(self.allowed_matches):
            raise ValueError("Unknown matching options")


AnswerDefinition = ValueDefinition | ChoiceDefinition | MatchingDefinition
