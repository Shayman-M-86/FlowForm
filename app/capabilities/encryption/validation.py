"""Compile pinned survey definitions and validate complete snapshots."""

from app.capabilities.encryption.errors import UnsupportedDefinitionError
from app.models.schema.submissions import MAX_FIELDS, AnswerDefinition, SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.document import InputBlock
from app.models.schema.survey_document.fields import MultipleChoiceInteraction, SingleChoiceInteraction, SurveyField

FIELD_TYPES = {
    "short_text": {"string"},
    "long_text": {"string"},
    "number": {"integer", "number"},
    "rating": {"integer", "number"},
    "boolean": {"boolean"},
    "date": {"date"},
    "single_choice": {"choice"},
    "multiple_choice": {"choice_set"},
}


def compile_field(field: SurveyField) -> AnswerDefinition:
    options = None
    if isinstance(field.interaction, SingleChoiceInteraction | MultipleChoiceInteraction):
        options = tuple(option.uuid for option in field.interaction.options)
    if field.answerSpec.type not in FIELD_TYPES[field.interaction.kind]:
        raise ValueError("field interaction and answer specification disagree")
    return AnswerDefinition(field_uuid=field.uuid, answer_spec=field.answerSpec, allowed_options=options)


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


def validate_snapshot(snapshot: SubmissionSnapshot, definitions: tuple[AnswerDefinition, ...]) -> None:
    by_id = {definition.field_uuid: definition for definition in definitions}
    for answer in snapshot.answers:
        definition = by_id.get(answer.field_uuid)
        if definition is None:
            raise ValueError("unknown field identity")
        if answer.state == "answered":
            definition.check(answer.answer_value)
