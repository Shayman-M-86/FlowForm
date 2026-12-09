"""Response parsing and survey-specific checking are independent boundaries."""

import json
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError

from app.models.schema.survey_document import Answer, AnswerDefinition
from app.models.schema.survey_document.response.answers import AnsweredAnswer
from app.models.schema.survey_document.types import COLLECTION_MAX, LONG_STRING_MAX, MAX_SAFE_INTEGER
from app.models.schema.survey_document.validation.definitions import ChoiceDefinition, MatchingDefinition, ValueDefinition
from app.models.schema.survey_document.validation.submissions import MAX_FIELDS, SubmissionSnapshot
from app.models.schema.survey_document.validation.validator import validate_answer, validate_snapshot

FIELD = UUID(int=1)
OPTION = UUID(int=2)
ANSWERS = TypeAdapter(Answer)


def answer(value):
    return {"field_uuid": str(FIELD), "state": "answered", "answer_value": value}


def definition(kind="integer", required=True, **constraints):
    return ValueDefinition.model_validate(
        {"field_uuid": FIELD, "answer_spec": {"type": kind, "required": required, "constraints": constraints or None}}
    )


@pytest.mark.parametrize("json_input", [False, True])
@pytest.mark.parametrize(
    "value",
    ["x" * (LONG_STRING_MAX + 1), [str(OPTION)] * (COLLECTION_MAX + 1), float("inf"), float("nan"), MAX_SAFE_INTEGER + 1, -MAX_SAFE_INTEGER - 1],
)
def test_platform_limits_apply_without_a_survey(value, json_input):
    raw = answer(value)
    with pytest.raises(ValidationError):
        if json_input:
            ANSWERS.validate_json(json.dumps(raw))
        else:
            ANSWERS.validate_python(raw)


@pytest.mark.parametrize("value", ["x" * LONG_STRING_MAX, [str(OPTION)] * COLLECTION_MAX, MAX_SAFE_INTEGER, -MAX_SAFE_INTEGER, 1.5, False])
def test_platform_limits_accept_their_boundaries_and_preserve_values(value):
    parsed = ANSWERS.validate_json(json.dumps(answer(value)))
    assert parsed.model_dump(mode="json") == answer(value)


def test_matching_values_have_platform_limits_without_a_survey():
    pair = {"prompt_uuid": str(FIELD), "match_uuid": str(OPTION)}
    ANSWERS.validate_python(answer({"pairs": [pair] * COLLECTION_MAX}))
    for bad in ({"pairs": [pair] * (COLLECTION_MAX + 1)}, {"pairs": [pair | {"match_uuid": "invalid"}]}, {"pairs": [], "extra": 1}):
        with pytest.raises(ValidationError):
            ANSWERS.validate_python(answer(bad))


def test_response_does_not_apply_the_survey_bounds_until_validation():
    snapshot = SubmissionSnapshot(answers=[answer("longer than the author's limit")])
    validate_snapshot(snapshot, (definition("string", maxLength=100),))
    with pytest.raises(ValueError, match="maxLength"):
        validate_snapshot(snapshot, (definition("string", maxLength=3),))
    with pytest.raises(ValueError, match="type"):
        validate_snapshot(snapshot, (definition(),))


@pytest.mark.parametrize("answers", [[], [{"field_uuid": str(FIELD), "state": "cleared"}]])
def test_drafts_allow_required_fields_to_be_omitted_or_cleared(answers):
    snapshot = SubmissionSnapshot(answers=answers)
    validate_snapshot(snapshot, (definition(),))
    with pytest.raises(ValueError, match="(?i)required"):
        validate_snapshot(snapshot, (definition(),), complete=True)
    validate_snapshot(snapshot, (definition(required=False),), complete=True)


@pytest.mark.parametrize("kind,value", [("integer", 0), ("boolean", False), ("string", "")])
def test_completion_uses_answered_state_rather_than_truthiness(kind, value):
    spec = ValueDefinition.model_validate({"field_uuid": FIELD, "answer_spec": {"type": kind, "required": True}})
    validate_snapshot(SubmissionSnapshot(answers=[answer(value)]), (spec,), complete=True)


def test_duplicate_and_unknown_identities_are_rejected_for_both_states():
    for state in ("answered", "cleared"):
        raw = answer(1) if state == "answered" else {"field_uuid": str(FIELD), "state": "cleared"}
        with pytest.raises(ValueError, match="(?i)duplicate answer field"):
            validate_snapshot(SubmissionSnapshot(answers=[raw, raw]), (definition(),))
        with pytest.raises(ValueError, match="(?i)unknown field"):
            validate_snapshot(SubmissionSnapshot(answers=[raw | {"field_uuid": str(OPTION)}]), (definition(),))
        with pytest.raises(ValueError, match="does not match"):
            validate_answer(ANSWERS.validate_python(raw | {"field_uuid": str(OPTION)}), definition())
    with pytest.raises(ValueError, match="(?i)duplicate definition"):
        validate_snapshot(SubmissionSnapshot(answers=[]), (definition(), definition()))


@pytest.mark.parametrize("kind,value", [("choice", str(OPTION)), ("choice_set", [str(OPTION)])])
def test_option_membership_requires_a_trusted_definition(kind, value):
    spec = ChoiceDefinition.model_validate({"field_uuid": FIELD, "answer_spec": {"type": kind, "required": False}, "allowed_options": [OPTION]})
    parsed = ANSWERS.validate_python(answer(value))
    validate_answer(parsed, spec)
    empty = spec.model_copy(update={"allowed_options": ()})
    with pytest.raises(ValueError, match="(?i)unknown choice"):
        validate_answer(parsed, empty)


def test_signed_choice_criteria_refuse_duplicate_options_when_parsed():
    with pytest.raises(ValidationError, match="duplicate option"):
        TypeAdapter(AnswerDefinition).validate_python(
            {"field_uuid": FIELD, "answer_spec": {"type": "choice", "required": False}, "allowed_options": [OPTION, OPTION]}
        )


def matching_definition(**constraints):
    return MatchingDefinition.model_validate(
        {
            "field_uuid": FIELD,
            "answer_spec": {"type": "matching", "required": True, "constraints": constraints or None},
            "allowed_prompts": [FIELD],
            "allowed_matches": [OPTION],
        }
    )


def pairs(*items):
    return answer({"pairs": [{"prompt_uuid": str(prompt), "match_uuid": str(match)} for prompt, match in items]})


def test_matching_requires_offered_prompts_and_matches():
    spec = matching_definition()
    validate_answer(ANSWERS.validate_python(pairs((FIELD, OPTION))), spec)
    with pytest.raises(ValueError, match="(?i)unknown matching prompts"):
        validate_answer(ANSWERS.validate_python(pairs((OPTION, OPTION))), spec)
    with pytest.raises(ValueError, match="(?i)unknown matching matches"):
        validate_answer(ANSWERS.validate_python(pairs((FIELD, FIELD))), spec)
    with pytest.raises(ValueError, match="type"):
        validate_answer(ANSWERS.validate_python(answer([str(OPTION)])), spec)


def test_matching_completion_and_pair_bounds():
    spec = matching_definition(minPairs=1)
    snapshot = SubmissionSnapshot(answers=[pairs()])
    with pytest.raises(ValueError, match="minPairs"):
        validate_snapshot(snapshot, (spec,))
    validate_snapshot(SubmissionSnapshot(answers=[pairs((FIELD, OPTION))]), (spec,), complete=True)
    with pytest.raises(ValueError, match="(?i)required"):
        validate_snapshot(SubmissionSnapshot(answers=[]), (spec,), complete=True)


@pytest.mark.parametrize("repeated", [{"allowed_prompts": [FIELD, FIELD]}, {"allowed_matches": [OPTION, OPTION]}])
def test_signed_matching_criteria_refuse_duplicate_identities(repeated):
    raw = {"field_uuid": FIELD, "answer_spec": {"type": "matching", "required": False}, "allowed_prompts": [FIELD], "allowed_matches": [OPTION]}
    assert isinstance(TypeAdapter(AnswerDefinition).validate_python(raw), MatchingDefinition)
    with pytest.raises(ValidationError, match="duplicate matching"):
        TypeAdapter(AnswerDefinition).validate_python(raw | repeated)


def test_duplicate_selections_and_noncanonical_single_choices_are_rejected():
    spec = ChoiceDefinition.model_validate(
        {"field_uuid": FIELD, "answer_spec": {"type": "choice_set", "required": False}, "allowed_options": [OPTION]}
    )
    with pytest.raises(ValueError, match="duplicate choices"):
        validate_answer(ANSWERS.validate_python(answer([str(OPTION), str(OPTION)])), spec)
    single = ChoiceDefinition.model_validate({"field_uuid": FIELD, "answer_spec": {"type": "choice", "required": False}, "allowed_options": [OPTION]})
    with pytest.raises(ValueError, match="canonical"):
        validate_answer(ANSWERS.validate_python(answer(OPTION.hex)), single)


def test_snapshot_has_a_platform_field_limit_and_private_parsing_errors():
    with pytest.raises(ValidationError):
        SubmissionSnapshot(answers=[answer(1)] * (MAX_FIELDS + 1))
    secret = "private-response-" * LONG_STRING_MAX
    with pytest.raises(ValidationError) as error:
        AnsweredAnswer.model_validate(answer(secret))
    assert secret not in str(error.value)
