"""The survey document and answer models (app/models/schema/survey_document)."""

import ast
import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.models.schema.survey_document import AnswerData, AnswerSpec, SurveyContent
from app.models.schema.survey_document.answers import AnsweredAnswer
from app.models.schema.survey_document.conditions import Condition, OrderedComparison
from app.models.schema.survey_document.document import HeadingContent, NoticeContent, SurveySection
from app.models.schema.survey_document.fields import Interaction, TextInteraction

FIELD = "10000000-0000-4000-8000-000000000001"
OPTION = "20000000-0000-4000-8000-000000000001"
ANSWERS = TypeAdapter(AnswerData)
SPECS = TypeAdapter(AnswerSpec)
CONDITIONS = TypeAdapter(Condition)
INTERACTIONS = TypeAdapter(Interaction)


def answered(spec, value) -> dict:
    return {"state": "answered", "answer_spec": spec, "answer_value": value}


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
    for raw in [
        {"kind": "rating", "presentation": "radio"},
        {"kind": "boolean", "presentation": "calendar"},
        {"kind": "single_choice", "presentation": "checkboxes", "options": []},
        {"kind": "multiple_choice", "presentation": "radio", "options": []},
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
        ({"type": "object", "required": True, "valueType": "matching"}, {"pairs": [{"prompt_uuid": FIELD, "match_uuid": OPTION}]}),
    ],
)
def test_answers_round_trip(spec, value):
    raw = answered(spec, value)
    assert ANSWERS.validate_json(json.dumps(raw)).model_dump(mode="json", exclude_unset=True) == raw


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
        ({"type": "object", "required": True}, {}),
        ({"type": "object", "required": True, "valueType": "matching"}, {"pairs": [{"prompt_id": "a"}]}),
        ({"type": "object", "required": True, "valueType": "matching"}, "pairs"),
    ],
)
def test_answers_that_do_not_fit_their_spec_are_refused(spec, value):
    with pytest.raises(ValidationError):
        ANSWERS.validate_json(json.dumps(answered(spec, value)))


@pytest.mark.parametrize("value", [1, 1.5])
def test_a_number_answer_keeps_integer_and_decimal_values(value):
    answer = AnsweredAnswer.model_validate(answered({"type": "number", "required": True}, value))
    assert type(answer.answer_value) is type(value)
    assert answer.answer_value == value


def test_answers_refuse_arbitrary_json_and_keep_the_matching_shape():
    for bad in [{"anything": [1, {"nested": True}]}, [1, 2], None]:
        with pytest.raises(ValidationError):
            AnsweredAnswer.model_validate(answered({"type": "string", "required": True}, bad))
    pair = {"prompt_uuid": FIELD, "match_uuid": OPTION}
    matching = AnsweredAnswer.model_validate(answered({"type": "object", "required": True, "valueType": "matching"}, {"pairs": [pair]}))
    assert matching.model_dump(mode="json")["answer_value"] == {"pairs": [pair]}


def test_a_cleared_answer_has_no_value_and_may_keep_its_spec():
    raw: dict[str, object] = {"state": "cleared"}
    assert ANSWERS.validate_json(json.dumps(raw)).model_dump(mode="json", exclude_unset=True) == raw
    raw["answer_spec"] = {"type": "integer", "required": True}
    ANSWERS.validate_json(json.dumps(raw))
    raw["answer_value"] = None
    with pytest.raises(ValidationError):
        ANSWERS.validate_json(json.dumps(raw))


@pytest.mark.parametrize("missing", ["answer_value", "answer_spec", "state"])
def test_an_answer_needs_its_state_spec_and_value(missing):
    raw = answered({"type": "integer", "required": True}, 24)
    del raw[missing]
    with pytest.raises(ValidationError):
        ANSWERS.validate_json(json.dumps(raw))


def test_survey_document_models_have_no_raw_scalar_or_arbitrary_json_fields():
    root = Path(__file__).resolve().parents[1] / "app/models/schema/survey_document"
    for path in root.glob("*.py"):
        for cls in ast.parse(path.read_text()).body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for field in cls.body:
                if isinstance(field, ast.AnnAssign):
                    names = {n.id for n in ast.walk(field.annotation) if isinstance(n, ast.Name)}
                    assert not names & {"str", "int", "JsonValue", "Any", "dict"}, (path, cls.name)
