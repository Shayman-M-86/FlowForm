"""Compare parsed responses with trusted survey definitions.

Response parsing enforces platform limits. These functions enforce only the
relationship to a survey: types, authored bounds, identities and offered options,
prompts and matches.
Draft snapshots may omit or clear required answers. Completed snapshots must
explicitly answer each required field; false and zero are valid answers.
"""

from typing import TYPE_CHECKING
from uuid import UUID

from app.models.schema.survey_document.definition.answer_spec import (
    BooleanAnswerSpec,
    ChoiceAnswerSpec,
    ChoiceSetAnswerSpec,
    DateAnswerSpec,
    NumericAnswerSpec,
    StringAnswerSpec,
)
from app.models.schema.survey_document.response.answers import Answer
from app.models.schema.survey_document.response.values import (
    MatchingValue,
    ResponseChoiceSet,
    ResponseDate,
    ResponseNumber,
    ResponseString,
)
from app.models.schema.survey_document.validation.definitions import AnswerDefinition, ChoiceDefinition, MatchingDefinition, ValueDefinition

if TYPE_CHECKING:
    from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot


# flowcheck: ignore[FF-C-004] explicit dispatch covers the supported answer/spec pairs; keeping their rejection checks together makes the accepted wire formats visible
def validate_answer(
    answer: Answer,
    definition: AnswerDefinition,
    *,
    complete: bool = False,
) -> None:
    if answer.field_uuid != definition.field_uuid:
        raise ValueError("Answer field UUID does not match definition")

    if answer.state == "cleared":
        if complete and definition.answer_spec.required:
            raise ValueError("Required field is unanswered")
        return

    value = answer.answer_value

    match value, definition:
        case ResponseString(), ValueDefinition(answer_spec=StringAnswerSpec() as spec):
            value.validate_against(spec)

        case ResponseNumber(), ValueDefinition(answer_spec=NumericAnswerSpec() as spec):
            value.validate_against(spec)

        case ResponseDate(), ValueDefinition(answer_spec=DateAnswerSpec() as spec):
            value.validate_against(spec)

        case ResponseString(), ValueDefinition(answer_spec=DateAnswerSpec() as spec):
            ResponseDate.model_validate(value.root).validate_against(spec)

        case ResponseString(), ChoiceDefinition(answer_spec=ChoiceAnswerSpec()):
            try:
                option = UUID(value.root)
            except ValueError as error:
                raise ValueError("Expected a canonical choice UUID") from error
            if str(option) != value.root:
                raise ValueError("Expected a canonical choice UUID")
            if option not in definition.allowed_options:
                raise ValueError("Unknown choice options")

        case bool(), ValueDefinition(answer_spec=BooleanAnswerSpec()):
            pass

        case ResponseChoiceSet(), ChoiceDefinition(answer_spec=ChoiceAnswerSpec()):
            if len(value.root) != 1:
                raise ValueError("Expected exactly one choice")
            definition.validate_identities(value)

        case ResponseChoiceSet(), ChoiceDefinition(answer_spec=ChoiceSetAnswerSpec() as spec):
            value.validate_against(spec)
            definition.validate_identities(value)

        case MatchingValue(), MatchingDefinition():
            value.validate_against(definition.answer_spec)
            definition.validate_identities(value)

        case _:
            raise ValueError("Answer type does not match definition")


def validate_snapshot(
    snapshot: SubmissionSnapshot,
    definitions: tuple[AnswerDefinition, ...],
    *,
    complete: bool = False,
) -> None:
    """Validate a replacement snapshot against trusted definitions."""

    by_id = {definition.field_uuid: definition for definition in definitions}

    if len(by_id) != len(definitions):
        raise ValueError("Duplicate definition field identities")

    seen: set[UUID] = set()

    for answer in snapshot.answers:
        field_uuid = answer.field_uuid

        if field_uuid in seen:
            raise ValueError("Duplicate answer field identities")

        if (definition := by_id.get(field_uuid)) is None:
            raise ValueError("Unknown field identity")

        validate_answer(answer, definition, complete=complete)
        seen.add(field_uuid)

    if complete and any(definition.answer_spec.required and definition.field_uuid not in seen for definition in definitions):
        raise ValueError("Required field is unanswered")
