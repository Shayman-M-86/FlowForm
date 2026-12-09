"""The survey document and answer models (app/models/schema/survey_document)."""

import ast
import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.models.schema.survey_document import Answer, AnswerSpec, AnswerValue, SurveyContent
from app.models.schema.survey_document.definition.conditions import Condition, OrderedComparison
from app.models.schema.survey_document.definition.document import HeadingContent, NoticeContent, SurveySection
from app.models.schema.survey_document.definition.fields import Interaction, TextInteraction
from app.models.schema.survey_document.response.answers import AnsweredAnswer
from app.models.schema.survey_document.response.values import ResponseNumber
from app.models.schema.survey_document.validation.definitions import ChoiceDefinition, MatchingDefinition, ValueDefinition
from app.models.schema.survey_document.validation.validator import validate_answer

FIELD = "10000000-0000-4000-8000-000000000001"
OPTION = "20000000-0000-4000-8000-000000000001"
ANSWERS = TypeAdapter(Answer)
VALUES = TypeAdapter(AnswerValue)
SPECS = TypeAdapter(AnswerSpec)
CONDITIONS = TypeAdapter(Condition)
INTERACTIONS = TypeAdapter(Interaction)


def answered(value) -> dict:
    return {"field_uuid": FIELD, "state": "answered", "answer_value": value}


def check(spec, value) -> None:
    """Parse the value as an answer would carry it, then check it against the spec."""
    raw = {"field_uuid": FIELD, "answer_spec": SPECS.validate_python(spec)}
    if spec["type"] in ("choice", "choice_set"):
        definition = ChoiceDefinition.model_validate(raw | {"allowed_options": [OPTION]})
    elif spec["type"] == "matching":
        definition = MatchingDefinition.model_validate(raw | {"allowed_prompts": [FIELD, OPTION], "allowed_matches": [OPTION]})
    else:
        definition = ValueDefinition.model_validate(raw)
    validate_answer(ANSWERS.validate_json(json.dumps(answered(value))), definition)


# Documents


@pytest.mark.parametrize("metadata", [{"versionId": 1}, {"revision": 1}, {"status": "draft"}, {"projectName": "P"}])
def test_survey_content_rejects_version_metadata(metadata):
    payload = {"title": "Survey", "sections": []}
    assert SurveyContent.model_validate(payload).sections == []
    with pytest.raises(ValidationError):
        SurveyContent.model_validate(payload | metadata)


def test_a_document_round_trips_and_refuses_unknown_field_properties():
    raw: dict = {
        "title": "Screening",
        "workflow": {
            "rules": [
                {
                    "id": "underage",
                    "enabled": True,
                    "when": {"not": {"fieldUuid": FIELD, "operator": "is_answered"}},
                    "outcome": "unanswered",
                }
            ]
        },
        "sections": [
            {
                "id": "eligibility",
                "title": "Eligibility",
                "blocks": [
                    {"id": "heading", "type": "heading", "content": {"text": "Welcome", "level": 1}},
                    {
                        "id": "age_input",
                        "type": "input",
                        "field": {
                            "id": "age",
                            "uuid": FIELD,
                            "prompt": "How old are you?",
                            "interaction": {"kind": "number", "suffix": "years"},
                            "answerSpec": {"type": "integer", "required": True},
                        },
                    },
                ],
            }
        ],
    }
    model = SurveyContent.model_validate_json(json.dumps(raw))
    assert model.model_dump(mode="json", exclude_unset=True) == raw
    raw["sections"][0]["blocks"][1]["field"]["key"] = "legacy"
    with pytest.raises(ValidationError):
        SurveyContent.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize("bad", [0, 7, True, "1"])
def test_heading_levels_are_bounded_integers(bad):
    HeadingContent(text="Heading", level=6)
    with pytest.raises(ValidationError):
        HeadingContent(text="Heading", level=bad)


def test_notice_and_section_text_rules():
    assert NoticeContent(tone="info", title=" Notice ", text="  content  ").text == "  content  "
    for bad in [{"tone": "arbitrary"}, {"title": " "}, {"title": "x" * 201}, {"text": "x" * 10001}, {"text": "   "}]:
        with pytest.raises(ValidationError):
            NoticeContent.model_validate({"tone": "info", "title": "Notice", "text": "Text"} | bad)
    with pytest.raises(ValidationError):
        SurveySection(id="s", title=" ", blocks=[])


def test_interactions_expose_only_their_presentations():
    TextInteraction(kind="short_text", placeholder="x" * 200)
    with pytest.raises(ValidationError):
        TextInteraction(kind="short_text", placeholder="x" * 201)
    matching = {
        "kind": "matching",
        "presentation": "drag_and_drop",
        "prompts": [{"id": "p", "uuid": FIELD, "label": "Prompt"}],
        "matches": [{"id": "m", "uuid": OPTION, "label": "Match"}],
    }
    assert INTERACTIONS.dump_python(INTERACTIONS.validate_python(matching), mode="json") == matching
    for raw in [
        {"kind": "rating", "presentation": "radio"},
        {"kind": "boolean", "presentation": "calendar"},
        {"kind": "single_choice", "presentation": "checkboxes", "options": []},
        {"kind": "multiple_choice", "presentation": "radio", "options": []},
        {"kind": "matching", "presentation": "checkboxes", "prompts": [], "matches": []},
        {"kind": "matching", "prompts": []},
        {"kind": "matching", "prompts": [], "matches": [{"id": "m", "uuid": OPTION, "label": " "}]},
    ]:
        with pytest.raises(ValidationError):
            INTERACTIONS.validate_python(raw)


# Conditions


def test_conditions_are_operator_specific_and_recursive():
    raw = {
        "all": [
            {"fieldUuid": FIELD, "operator": "greater_than", "value": 18},
            {"not": {"fieldUuid": FIELD, "operator": "is_answered"}},
        ]
    }
    assert CONDITIONS.dump_python(CONDITIONS.validate_python(raw), mode="json", exclude_unset=True) == raw
    for bad in [
        {"fieldUuid": FIELD, "operator": "greater_than", "value": True},
        {"fieldUuid": FIELD, "operator": "less_than", "value": "not a date"},
        {"fieldUuid": FIELD, "operator": "equals", "value": {"anything": []}},
        {"fieldUuid": FIELD, "operator": "is_answered", "value": None},
        {"all": []},
    ]:
        with pytest.raises(ValidationError):
            CONDITIONS.validate_python(bad)
    dated = CONDITIONS.validate_python({"fieldUuid": FIELD, "operator": "less_than", "value": "2026-11-18"})
    assert isinstance(dated, OrderedComparison) and dated.value == date(2026, 11, 18)


# Answer specs


def test_answer_bounds_are_typed_and_ordered():
    raw = {"type": "date", "required": True, "constraints": {"min": "2026-01-01", "max": "2026-12-31"}}
    assert SPECS.dump_python(SPECS.validate_python(raw), mode="json", exclude_unset=True) == raw
    for constraints in [{"min": "2026-02-30"}, {"min": 0}, {"min": "2026-12-31", "max": "2026-01-01"}]:
        with pytest.raises(ValidationError):
            SPECS.validate_python(raw | {"constraints": constraints})
    for bad in [
        {"type": "string", "required": True, "constraints": {"minLength": -1}},
        {"type": "string", "required": True, "constraints": {"minLength": 3, "maxLength": 2}},
        {"type": "integer", "required": True, "constraints": {"min": 10, "max": 0}},
        {"type": "choice_set", "required": True, "constraints": {"minSelections": 2, "maxSelections": 1}},
        {"type": "matching", "required": True, "constraints": {"minPairs": 2, "maxPairs": 1}},
        {"type": "matching", "required": True, "constraints": {"minSelections": 1}},
        {"type": "matching", "required": True, "constraints": {"distinctMatches": 1}},
    ]:
        with pytest.raises(ValidationError):
            SPECS.validate_python(bad)


# Answers


@pytest.mark.parametrize(
    ("spec", "value"),
    [
        ({"type": "string", "required": True}, "hello"),
        ({"type": "string", "required": True, "constraints": {"minLength": 2, "maxLength": 5}}, "hello"),
        ({"type": "integer", "required": True, "constraints": {"min": 0, "max": 120}}, 24),
        ({"type": "number", "required": False}, 7.5),
        ({"type": "number", "required": False}, 7),
        ({"type": "boolean", "required": True}, False),
        ({"type": "date", "required": True}, "2026-11-18"),
        ({"type": "date", "required": True, "constraints": {"min": "2026-01-01", "max": "2026-12-31"}}, "2026-11-18"),
        ({"type": "choice", "required": True}, OPTION),
        ({"type": "choice_set", "required": False}, [OPTION]),
        ({"type": "choice_set", "required": False, "constraints": {"minSelections": 1, "maxSelections": 1}}, [OPTION]),
        ({"type": "matching", "required": True}, {"pairs": [{"prompt_uuid": FIELD, "match_uuid": OPTION}]}),
        (
            {"type": "matching", "required": True, "constraints": {"minPairs": 2, "maxPairs": 2}},
            {"pairs": [{"prompt_uuid": FIELD, "match_uuid": OPTION}, {"prompt_uuid": OPTION, "match_uuid": OPTION}]},
        ),
    ],
)
def test_values_that_fit_their_spec_round_trip(spec, value):
    check(spec, value)
    raw = answered(value)
    assert ANSWERS.validate_json(json.dumps(raw)).model_dump(mode="json") == raw


@pytest.mark.parametrize(
    ("spec", "value"),
    [
        ({"type": "integer", "required": True}, True),
        ({"type": "integer", "required": True}, 1.5),
        ({"type": "number", "required": True}, "24"),
        ({"type": "number", "required": True}, False),
        ({"type": "boolean", "required": True}, 1),
        ({"type": "string", "required": True}, None),
        ({"type": "string", "required": True}, 5),
        ({"type": "string", "required": True, "constraints": {"maxLength": 2}}, "long"),
        ({"type": "string", "required": True, "constraints": {"minLength": 5}}, "abc"),
        ({"type": "integer", "required": True, "constraints": {"max": 10}}, 11),
        ({"type": "integer", "required": True, "constraints": {"min": 10}}, 9),
        ({"type": "date", "required": True}, "2026-02-30"),
        ({"type": "date", "required": True}, "18-06-2026"),
        ({"type": "date", "required": True}, 20261118),
        ({"type": "date", "required": True, "constraints": {"max": "2026-01-01"}}, "2026-11-18"),
        ({"type": "choice", "required": True}, "readable_option_id"),
        ({"type": "choice_set", "required": True}, {"selected": [OPTION]}),
        ({"type": "choice_set", "required": True}, OPTION),
        ({"type": "choice_set", "required": True, "constraints": {"minSelections": 1}}, []),
        ({"type": "choice_set", "required": True, "constraints": {"maxSelections": 1}}, [OPTION, OPTION]),
        ({"type": "matching", "required": True}, {"pairs": [{"prompt_id": "a"}]}),
        ({"type": "matching", "required": True}, "pairs"),
        ({"type": "matching", "required": True}, [OPTION]),
        ({"type": "matching", "required": True}, {"pairs": [{"prompt_uuid": FIELD, "match_uuid": OPTION}] * 2}),
        ({"type": "matching", "required": True, "constraints": {"minPairs": 1}}, {"pairs": []}),
        ({"type": "matching", "required": True, "constraints": {"maxPairs": 0}}, {"pairs": [{"prompt_uuid": FIELD, "match_uuid": OPTION}]}),
        (
            {"type": "matching", "required": True, "constraints": {"distinctMatches": True}},
            {"pairs": [{"prompt_uuid": FIELD, "match_uuid": OPTION}, {"prompt_uuid": OPTION, "match_uuid": OPTION}]},
        ),
    ],
)
def test_values_that_do_not_fit_their_spec_are_refused(spec, value):
    with pytest.raises(ValueError):
        check(spec, value)


@pytest.mark.parametrize("value", [1, 1.5])
def test_a_number_answer_keeps_integer_and_decimal_values(value):
    answer = AnsweredAnswer.model_validate(answered(value))
    check({"type": "number", "required": True}, value)
    assert isinstance(answer.answer_value, ResponseNumber)
    assert type(answer.answer_value.root) is type(value)
    assert answer.answer_value.root == value


def test_answers_refuse_arbitrary_json_and_keep_the_matching_shape():
    for bad in [{"anything": [1, {"nested": True}]}, [1, 2], None]:
        with pytest.raises(ValidationError):
            AnsweredAnswer.model_validate(answered(bad))
    pair = {"prompt_uuid": FIELD, "match_uuid": OPTION}
    matching = AnsweredAnswer.model_validate(answered({"pairs": [pair]}))
    assert matching.model_dump(mode="json")["answer_value"] == {"pairs": [pair]}


def test_a_cleared_answer_names_its_field_and_has_no_value():
    raw = {"field_uuid": FIELD, "state": "cleared"}
    assert ANSWERS.validate_json(json.dumps(raw)).model_dump(mode="json") == raw
    with pytest.raises(ValidationError):
        ANSWERS.validate_json(json.dumps(raw | {"answer_value": None}))


@pytest.mark.parametrize("missing", ["answer_value", "field_uuid", "state"])
def test_an_answer_needs_its_field_state_and_value(missing):
    raw = answered(24)
    del raw[missing]
    with pytest.raises(ValidationError):
        ANSWERS.validate_json(json.dumps(raw))


def test_an_answer_never_carries_its_own_spec():
    with pytest.raises(ValidationError):
        ANSWERS.validate_json(json.dumps(answered(24) | {"answer_spec": {"type": "integer", "required": False}}))


def test_survey_document_models_have_no_raw_scalar_or_arbitrary_json_fields():
    def unconstrained(node):
        match node:
            case ast.Subscript(value=ast.Name(id="Annotated"), slice=ast.Tuple(elts=[ast.Name(id="str"), *metadata])):
                if any(
                    isinstance(item, ast.Call)
                    and isinstance(item.func, ast.Name)
                    and item.func.id == "StringConstraints"
                    and any(keyword.arg == "max_length" for keyword in item.keywords)
                    for item in metadata
                ):
                    return False
        return (isinstance(node, ast.Name) and node.id in {"str", "int", "JsonValue", "Any", "dict"}) or any(
            unconstrained(child) for child in ast.iter_child_nodes(node)
        )

    root = Path(__file__).resolve().parents[1] / "app/models/schema/survey_document"
    for path in root.rglob("*.py"):
        for cls in ast.parse(path.read_text()).body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for field in cls.body:
                if isinstance(field, ast.AnnAssign):
                    assert not unconstrained(field.annotation), (path, cls.name)
