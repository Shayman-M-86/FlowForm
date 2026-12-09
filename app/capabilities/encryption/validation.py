"""Compile pinned survey definitions and validate complete snapshots."""

from app.capabilities.encryption.errors import UnsupportedDefinitionError
from app.models.schema.survey_document.validation.submissions import MAX_FIELDS
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.definition.document import InputBlock
from app.models.schema.survey_document.definition.fields import MatchingInteraction, MultipleChoiceInteraction, SingleChoiceInteraction, SurveyField
from app.models.schema.survey_document.validation.definitions import AnswerDefinition, ChoiceDefinition, MatchingDefinition, ValueDefinition
from app.models.schema.survey_document.validation.validator import validate_snapshot as validate_snapshot

FIELD_TYPES = {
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


def compile_field(field: SurveyField) -> AnswerDefinition:
    """The field's definition. Raises ValueError when profile 1 cannot carry it:
    an interaction and spec that disagree, or repeated options, prompts or matches."""
    if field.answerSpec.type not in FIELD_TYPES[field.interaction.kind]:
        raise ValueError("field interaction and answer specification disagree")
    if isinstance(field.interaction, MatchingInteraction):
        return MatchingDefinition.model_validate(
            {
                "field_uuid": field.uuid,
                "answer_spec": field.answerSpec,
                "allowed_prompts": tuple(prompt.uuid for prompt in field.interaction.prompts),
                "allowed_matches": tuple(match.uuid for match in field.interaction.matches),
            }
        )
    if not isinstance(field.interaction, SingleChoiceInteraction | MultipleChoiceInteraction):
        return ValueDefinition.model_validate({"field_uuid": field.uuid, "answer_spec": field.answerSpec})
    options = tuple(option.uuid for option in field.interaction.options)
    if len(set(options)) != len(options):
        raise ValueError("duplicate option identities")
    return ChoiceDefinition.model_validate({"field_uuid": field.uuid, "answer_spec": field.answerSpec, "allowed_options": options})


def compile_definitions(content: SurveyContent | None) -> tuple[AnswerDefinition, ...]:
    if content is None:
        raise UnsupportedDefinitionError
    try:
        definitions = tuple(compile_field(block.field) for section in content.sections for block in section.blocks if isinstance(block, InputBlock))
        if len(definitions) > MAX_FIELDS or len({definition.field_uuid for definition in definitions}) != len(definitions):
            raise ValueError("too many fields or duplicate field identities")
        return definitions
    except ValueError as error:
        raise UnsupportedDefinitionError from error
