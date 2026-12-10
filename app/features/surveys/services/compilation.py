"""Compile a validated survey's fields into the flattened answer definitions
submissions are checked against (see definitions.py).

This is a transformation, not a validation: the document already guarantees
each field's answer spec is sound, its interaction collects that spec's type,
the field limit, and distinct field keys and, within each field, distinct option, prompt and match keys.
"""

from app.capabilities.encryption.claims import DefinitionsTooLargeError as DefinitionsTooLargeError
from app.capabilities.encryption.claims import encode_definitions
from app.models.schema.survey_document.definition.answer_spec import (
    BooleanAnswerSpec,
    ChoiceAnswerSpec,
    ChoiceSetAnswerSpec,
    DateAnswerSpec,
    MatchingAnswerSpec,
    NumericAnswerSpec,
    StringAnswerSpec,
)
from app.models.schema.survey_document.definition.document import SurveyContent
from app.models.schema.survey_document.definition.fields import (
    MatchingInteraction,
    MultipleChoiceInteraction,
    SingleChoiceInteraction,
    SurveyField,
)
from app.models.schema.survey_document.definitions import (
    AnswerDefinition,
    BooleanDefinition,
    ChoiceDefinition,
    ChoiceSetDefinition,
    DateDefinition,
    IntegerDefinition,
    MatchingDefinition,
    NumberDefinition,
    StringDefinition,
)
from app.models.schema.survey_document.types import ChoiceOptionKey


def _options(field: SurveyField) -> frozenset[ChoiceOptionKey]:
    interaction = field.interaction
    if not isinstance(interaction, SingleChoiceInteraction | MultipleChoiceInteraction):
        raise ValueError("choice answers need a choice interaction")
    return frozenset(option.key for option in interaction.options)


# flowcheck: ignore[FF-C-004] one case per answer spec type; each maps its own bounds
def compile_field(field: SurveyField) -> AnswerDefinition:
    """The field's definition. ``required`` stays with the respondent's client."""
    key = field.key
    match field.answerSpec:
        case StringAnswerSpec() as spec:
            return StringDefinition(field_key=key, min=spec.min, max=spec.max)
        case NumericAnswerSpec(type="integer") as spec:
            return IntegerDefinition(field_key=key, min=spec.min, max=spec.max)
        case NumericAnswerSpec() as spec:
            return NumberDefinition(field_key=key, min=spec.min, max=spec.max)
        case BooleanAnswerSpec():
            return BooleanDefinition(field_key=key)
        case DateAnswerSpec() as spec:
            return DateDefinition(field_key=key, min=spec.min, max=spec.max)
        case ChoiceAnswerSpec():
            return ChoiceDefinition(field_key=key, allowed_options=_options(field))
        case ChoiceSetAnswerSpec() as spec:
            return ChoiceSetDefinition(field_key=key, allowed_options=_options(field), min=spec.min, max=spec.max)
        case MatchingAnswerSpec() as spec:
            interaction = field.interaction
            if not isinstance(interaction, MatchingInteraction):
                raise ValueError("matching answers need a matching interaction")
            return MatchingDefinition(
                field_key=key,
                allowed_prompts=frozenset(prompt.key for prompt in interaction.prompts),
                allowed_matches=frozenset(match.key for match in interaction.matches),
                min=spec.min,
                max=spec.max,
                distinct_matches=bool(spec.distinctMatches),
            )


def compile_claim(content: SurveyContent) -> str:
    """The claim for every answerable field's definition, in document order.
    Raises DefinitionsTooLargeError."""
    return encode_definitions(tuple(compile_field(field) for field in content.input_fields()))
