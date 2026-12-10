"""Answer decoding and survey-specific checking are independent boundaries."""

import json

import msgspec
import pytest

from app.features.respondent.services.snapshots import validate_answer, validate_snapshot
from app.models.schema.limits import COLLECTION_MAX, LONG_STRING_MAX, MAX_FIELDS, MAX_SAFE_INTEGER
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document.answers import Answer
from app.models.schema.survey_document.definitions import (
    ChoiceDefinition,
    ChoiceSetDefinition,
    IntegerDefinition,
    MatchingDefinition,
    NumberDefinition,
    StringDefinition,
)
from app.models.schema.survey_document.types import ChoiceOptionKey, MatchingMatchKey, MatchingPromptKey, SurveyFieldKey

FIELD = SurveyFieldKey(1)
OTHER_FIELD = SurveyFieldKey(2)
OPTION = ChoiceOptionKey(7)
ANSWER = msgspec.json.Decoder(Answer)
SNAPSHOT = msgspec.json.Decoder(SubmissionSnapshot)


def options(*keys: int) -> frozenset[ChoiceOptionKey]:
    return frozenset(ChoiceOptionKey(key) for key in keys)


def prompts(*keys: int) -> frozenset[MatchingPromptKey]:
    return frozenset(MatchingPromptKey(key) for key in keys)


def matches(*keys: int) -> frozenset[MatchingMatchKey]:
    return frozenset(MatchingMatchKey(key) for key in keys)


def answer(value, kind="integer", field=FIELD) -> dict:
    return {"type": kind, "field_key": field, "state": "answered", "answer_value": value}


def cleared(field=FIELD) -> dict:
    return {"type": "cleared", "field_key": field, "state": "cleared"}


def decode(raw: dict) -> Answer:
    return ANSWER.decode(json.dumps(raw))


def snapshot(*answers: dict) -> SubmissionSnapshot:
    return SNAPSHOT.decode(json.dumps({"answers": list(answers)}))


@pytest.mark.parametrize(
    "raw",
    [
        answer("x" * (LONG_STRING_MAX + 1), "string"),
        answer([OPTION] * (COLLECTION_MAX + 1), "choice_set"),
        answer(MAX_SAFE_INTEGER + 1),
        answer(-MAX_SAFE_INTEGER - 1),
        answer(float("inf"), "number"),
        answer(float("nan"), "number"),
        answer(1.0),
        answer(True),
        answer("1"),
        answer(256, "choice"),
        answer(-1, "choice"),
        answer(1, field=0),
        answer(1, field=65_536),
    ],
)
def test_platform_limits_apply_without_a_survey(raw):
    with pytest.raises(msgspec.DecodeError):
        decode(raw)


@pytest.mark.parametrize(
    "raw",
    [
        answer("x" * LONG_STRING_MAX, "string"),
        answer(list(range(COLLECTION_MAX)), "choice_set"),
        answer(MAX_SAFE_INTEGER),
        answer(-MAX_SAFE_INTEGER),
        answer(1.5, "number"),
        answer(3, "number"),
        answer(False, "boolean"),
        answer("2026-12-10", "date"),
        answer(255, "choice"),
        answer(1, field=65_535),
        cleared(),
    ],
)
def test_platform_limits_accept_their_boundaries_and_preserve_values(raw):
    assert json.loads(msgspec.json.encode(decode(raw))) == raw


def test_the_declared_type_selects_how_the_value_decodes():
    """A date stays a date and a choice stays a key: nothing is reinterpreted."""
    for raw in (
        answer("2026-1-1", "date"),
        answer("10", "choice"),
        answer({"pairs": []}, "choice_set"),
        {"field_key": FIELD, "state": "answered", "answer_value": 1},
    ):
        with pytest.raises(msgspec.DecodeError):
            decode(raw)
    for raw in (answer(1) | {"state": "cleared"}, cleared() | {"state": "answered"}, cleared() | {"answer_value": 1}):
        with pytest.raises(msgspec.DecodeError):
            decode(raw)


def test_matching_values_have_platform_limits_without_a_survey():
    pair = {"prompt_key": 0, "match_key": OPTION}
    decode(answer({"pairs": [pair | {"prompt_key": index} for index in range(COLLECTION_MAX)]}, "matching"))
    for bad in (
        {"pairs": [pair | {"prompt_key": index} for index in range(COLLECTION_MAX + 1)]},
        {"pairs": [pair | {"match_key": 256}]},
        {"pairs": [pair, pair]},
        {"pairs": [], "extra": 1},
    ):
        with pytest.raises(msgspec.DecodeError):
            decode(answer(bad, "matching"))


def test_answers_do_not_apply_the_survey_bounds_until_validation():
    given = snapshot(answer("longer than the author's limit", "string"))
    validate_snapshot(given, (StringDefinition(field_key=FIELD, max=100),))
    with pytest.raises(ValueError, match="longer than max"):
        validate_snapshot(given, (StringDefinition(field_key=FIELD, max=3),))
    with pytest.raises(ValueError, match="type"):
        validate_snapshot(given, (IntegerDefinition(field_key=FIELD),))


@pytest.mark.parametrize("answers", [[], [cleared()]])
def test_requiredness_is_never_checked_on_save(answers):
    """Requiredness is the respondent client's concern: definitions do not carry it."""
    assert "required" not in IntegerDefinition.__struct_fields__
    validate_snapshot(snapshot(*answers), (IntegerDefinition(field_key=FIELD, min=1),))


@pytest.mark.parametrize(
    "raw,definition", [(answer(3, "number"), IntegerDefinition(field_key=FIELD)), (answer(3), NumberDefinition(field_key=FIELD))]
)
def test_the_answer_type_must_be_the_definitions(raw, definition):
    with pytest.raises(ValueError, match="does not match definition"):
        validate_answer(decode(raw), definition)


def test_duplicate_and_unknown_keys_are_rejected_for_both_states():
    definition = IntegerDefinition(field_key=FIELD)
    for raw in (answer(1), cleared()):
        with pytest.raises(ValueError, match="(?i)duplicate answer field"):
            validate_snapshot(snapshot(raw, raw), (definition,))
        with pytest.raises(ValueError, match="(?i)unknown field"):
            validate_snapshot(snapshot(raw | {"field_key": OTHER_FIELD}), (definition,))
        with pytest.raises(ValueError, match="does not match"):
            validate_answer(decode(raw | {"field_key": OTHER_FIELD}), definition)


@pytest.mark.parametrize(
    "raw,definition",
    [
        (answer(OPTION, "choice"), ChoiceDefinition(field_key=FIELD, allowed_options=options(OPTION))),
        (answer([OPTION], "choice_set"), ChoiceSetDefinition(field_key=FIELD, allowed_options=options(OPTION))),
    ],
)
def test_option_membership_requires_a_trusted_definition(raw, definition):
    parsed = decode(raw)
    validate_answer(parsed, definition)
    with pytest.raises(ValueError, match="(?i)unknown choice"):
        validate_answer(parsed, msgspec.structs.replace(definition, allowed_options=options()))


def test_selection_bounds_and_duplicates():
    definition = ChoiceSetDefinition(field_key=FIELD, allowed_options=options(1, 2, 3), min=1, max=2)
    validate_answer(decode(answer([1, 2], "choice_set")), definition)
    with pytest.raises(ValueError, match="fewer selections than min"):
        validate_answer(decode(answer([], "choice_set")), definition)
    with pytest.raises(ValueError, match="more selections than max"):
        validate_answer(decode(answer([1, 2, 3], "choice_set")), definition)
    with pytest.raises(msgspec.ValidationError, match="duplicate choices"):
        decode(answer([1, 1], "choice_set"))


def pairs(*items):
    return answer({"pairs": [{"prompt_key": prompt, "match_key": match} for prompt, match in items]}, "matching")


def test_matching_requires_offered_prompts_and_matches():
    definition = MatchingDefinition(field_key=FIELD, allowed_prompts=prompts(0), allowed_matches=matches(OPTION))
    validate_answer(decode(pairs((0, OPTION))), definition)
    with pytest.raises(ValueError, match="(?i)unknown matching prompts"):
        validate_answer(decode(pairs((1, OPTION))), definition)
    with pytest.raises(ValueError, match="(?i)unknown matching matches"):
        validate_answer(decode(pairs((0, 0))), definition)
    with pytest.raises(ValueError, match="type"):
        validate_answer(decode(answer([OPTION], "choice_set")), definition)


def test_matching_pair_bounds_and_distinct_matches():
    definition = MatchingDefinition(field_key=FIELD, allowed_prompts=prompts(0, 1), allowed_matches=matches(OPTION), min=1)
    with pytest.raises(ValueError, match="fewer pairs than min"):
        validate_snapshot(snapshot(pairs()), (definition,))
    validate_snapshot(snapshot(pairs((0, OPTION), (1, OPTION))), (definition,))
    distinct = msgspec.structs.replace(definition, distinct_matches=True)
    with pytest.raises(ValueError, match="duplicate matching matches"):
        validate_snapshot(snapshot(pairs((0, OPTION), (1, OPTION))), (distinct,))


def test_snapshot_has_a_platform_field_limit_and_private_decoding_errors():
    with pytest.raises(msgspec.ValidationError):
        snapshot(*[answer(1, field=index + 1) for index in range(MAX_FIELDS + 1)])
    secret = "private-response-" * LONG_STRING_MAX
    with pytest.raises(msgspec.ValidationError) as error:
        decode(answer(secret, "string"))
    assert "private-response" not in str(error.value)
