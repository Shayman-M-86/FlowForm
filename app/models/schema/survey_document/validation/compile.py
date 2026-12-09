"""Compile a survey's fields into the answer definitions submissions are
checked against (see definitions.py). The document already guarantees a
field's interaction and answer spec agree, the field limit and distinct field
UUIDs; the definitions refuse repeated options, prompts or matches."""

from app.models.schema.survey_document.definition.document import SurveyContent
from app.models.schema.survey_document.definition.fields import MatchingInteraction, MultipleChoiceInteraction, SingleChoiceInteraction, SurveyField
from app.models.schema.survey_document.validation.definitions import AnswerDefinition, ChoiceDefinition, MatchingDefinition, ValueDefinition


def compile_field(field: SurveyField) -> AnswerDefinition:
    """The field's definition. Raises ValueError for repeated options, prompts or matches."""
    interaction = field.interaction
    if isinstance(interaction, MatchingInteraction):
        return MatchingDefinition.model_validate(
            {
                "field_uuid": field.uuid,
                "answer_spec": field.answerSpec,
                "allowed_prompts": tuple(prompt.uuid for prompt in interaction.prompts),
                "allowed_matches": tuple(match.uuid for match in interaction.matches),
            }
        )
    if isinstance(interaction, SingleChoiceInteraction | MultipleChoiceInteraction):
        return ChoiceDefinition.model_validate(
            {"field_uuid": field.uuid, "answer_spec": field.answerSpec, "allowed_options": tuple(option.uuid for option in interaction.options)}
        )
    return ValueDefinition.model_validate({"field_uuid": field.uuid, "answer_spec": field.answerSpec})


def compile_definitions(content: SurveyContent) -> tuple[AnswerDefinition, ...]:
    """Every answerable field's definition, in document order. Raises ValueError
    as compile_field does."""
    return tuple(compile_field(field) for field in content.input_fields())
