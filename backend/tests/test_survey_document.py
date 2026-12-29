"""The survey document and answer models (app/models/schema/survey_document)."""

import ast
import json
from datetime import date
from pathlib import Path
from typing import Any

import msgspec
import pytest
from pydantic import TypeAdapter, ValidationError

from app.features.respondent.services.snapshots import validate_answer
from app.features.surveys.services.compilation import compile_field
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document import types as document_types
from app.models.schema.survey_document.answers import Answer, NumberAnswer
from app.models.schema.survey_document.definition.answer_spec import AnswerSpec
from app.models.schema.survey_document.definition.conditions import Condition, ContainsComparison, OrderedComparison
from app.models.schema.survey_document.definition.document import HeadingContent, NoticeContent, SurveySection
from app.models.schema.survey_document.definition.fields import Interaction, SurveyField, TextInteraction

FIELD = 1
OPTION = 7
PROMPT = 3
ANSWERS = msgspec.json.Decoder(Answer)
SPECS = TypeAdapter(AnswerSpec)
CONDITIONS = TypeAdapter(Condition)
INTERACTIONS = TypeAdapter(Interaction)

# An interaction able to collect each answer type, offering OPTION, PROMPT and OPTION as a match.
COLLECTS = {
    "string": {"kind": "short_text"},
    "integer": {"kind": "number"},
    "number": {"kind": "number"},
    "boolean": {"kind": "boolean"},
    "date": {"kind": "date"},
    "choice": {"kind": "single_choice", "options": [{"id": "o", "key": OPTION, "label": "Option"}]},
    "choice_set": {"kind": "multiple_choice", "options": [{"id": "o", "key": OPTION, "label": "Option"}]},
    "matching": {
        "kind": "matching",
        "prompts": [{"id": "p", "key": PROMPT, "label": "Prompt"}, {"id": "q", "key": OPTION, "label": "Prompt 2"}],
        "matches": [{"id": "m", "key": OPTION, "label": "Match"}],
    },
}


def answered(value, kind: str) -> dict:
    return {"type": kind, "field_key": FIELD, "state": "answered", "answer_value": value}


def check(spec: dict, value) -> None:
    """Compile a field with this spec, decode the value as its typed answer, and validate it."""
    field = SurveyField.model_validate({"id": "f", "key": FIELD, "prompt": "Q", "interaction": COLLECTS[spec["type"]], "answerSpec": spec})
    validate_answer(ANSWERS.decode(json.dumps(answered(value, spec["type"]))), compile_field(field))


# Documents


def test_survey_content_rejects_version_metadata():
    payload = {"title": "Survey", "sections": []}
    assert SurveyContent.model_validate(payload).sections == []
    for metadata in [{"versionId": 1}, {"revision": 1}, {"status": "draft"}, {"projectName": "P"}]:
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
                    "when": {"not": {"fieldKey": FIELD, "operator": "is_answered"}},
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
                            "key": FIELD,
                            "prompt": "How old are you?",
                            "interaction": {"kind": "number", "suffix": "years"},
                            "answerSpec": {"type": "integer", "required": True, "min": 0},
                        },
                    },
                ],
            }
        ],
    }
    model = SurveyContent.model_validate_json(json.dumps(raw))
    assert model.model_dump(mode="json", exclude_unset=True) == raw
    raw["sections"][0]["blocks"][1]["field"]["uuid"] = "10000000-0000-4000-8000-000000000001"
    with pytest.raises(ValidationError):
        SurveyContent.model_validate_json(json.dumps(raw))


def input_block(index: int, key: object, readable: str) -> dict:
    field = {"id": readable, "key": key, "prompt": "Q", "interaction": {"kind": "boolean"}, "answerSpec": {"type": "boolean", "required": False}}
    return {"id": f"b{index}", "type": "input", "field": field}


def content(*blocks: dict) -> dict:
    return {"title": "Survey", "sections": [{"id": "s", "title": "S", "blocks": list(blocks)}]}


def test_field_keys_are_distinct_16_bit_integers_and_headings_are_bounded():
    with pytest.raises(ValidationError, match="duplicate field keys"):
        SurveyContent.model_validate(content(input_block(0, 1, "a"), input_block(1, 1, "b")))
    with pytest.raises(ValidationError, match="duplicate field ids"):
        SurveyContent.model_validate(content(input_block(0, 1, "a"), input_block(1, 2, "a")))
    SurveyContent.model_validate(content(input_block(0, 65_535, "a")))
    for key in [0, 65_536, True, 1.0, "1"]:
        with pytest.raises(ValidationError):
            SurveyContent.model_validate(content(input_block(0, key, "a")))
    HeadingContent(text="Heading", level=6)
    for bad in [0, 7, True, "1"]:
        with pytest.raises(ValidationError):
            HeadingContent.model_validate({"text": "Heading", "level": bad})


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
        "prompts": [{"id": "p", "key": 0, "label": "Prompt"}],
        "matches": [{"id": "m", "key": 255, "label": "Match"}],
    }
    assert INTERACTIONS.dump_python(INTERACTIONS.validate_python(matching), mode="json") == matching
    for raw in [
        {"kind": "rating", "presentation": "radio"},
        {"kind": "boolean", "presentation": "calendar"},
        {"kind": "single_choice", "presentation": "checkboxes", "options": []},
        {"kind": "multiple_choice", "presentation": "radio", "options": []},
        {"kind": "matching", "presentation": "checkboxes", "prompts": [], "matches": []},
        {"kind": "matching", "prompts": []},
        {"kind": "matching", "prompts": [], "matches": [{"id": "m", "key": OPTION, "label": " "}]},
        {"kind": "single_choice", "options": [{"id": "o", "key": 256, "label": "Option"}]},
        {"kind": "single_choice", "options": [{"id": "o", "key": 1, "label": "A"}, {"id": "p", "key": 1, "label": "B"}]},
        {"kind": "matching", "prompts": [{"id": "p", "key": 1, "label": "A"}, {"id": "q", "key": 1, "label": "B"}], "matches": []},
    ]:
        with pytest.raises(ValidationError):
            INTERACTIONS.validate_python(raw)


# Conditions


def test_conditions_are_operator_specific_and_recursive():
    raw = {
        "all": [
            {"fieldKey": FIELD, "operator": "greater_than", "value": 18},
            {"not": {"fieldKey": FIELD, "operator": "is_answered"}},
        ]
    }
    assert CONDITIONS.dump_python(CONDITIONS.validate_python(raw), mode="json", exclude_unset=True) == raw
    for bad in [
        {"fieldKey": FIELD, "operator": "greater_than", "value": True},
        {"fieldKey": FIELD, "operator": "less_than", "value": "not a date"},
        {"fieldKey": FIELD, "operator": "equals", "value": {"anything": []}},
        {"fieldKey": FIELD, "operator": "is_answered", "value": None},
        {"fieldKey": FIELD, "operator": "contains", "value": 256},
        {"all": []},
    ]:
        with pytest.raises(ValidationError):
            CONDITIONS.validate_python(bad)
    dated = CONDITIONS.validate_python({"fieldKey": FIELD, "operator": "less_than", "value": "2026-11-18"})
    assert isinstance(dated, OrderedComparison) and dated.value == date(2026, 11, 18)
    contains = CONDITIONS.validate_python({"fieldKey": FIELD, "operator": "contains", "value": OPTION})
    assert isinstance(contains, ContainsComparison) and contains.value == OPTION


# Answer specs


def test_answer_bounds_are_flat_typed_and_ordered():
    raw = {"type": "date", "required": True, "min": "2026-01-01", "max": "2026-12-31"}
    assert SPECS.dump_python(SPECS.validate_python(raw), mode="json", exclude_unset=True) == raw
    for bounds in [{"min": "2026-02-30"}, {"min": 0}, {"min": "2026-12-31", "max": "2026-01-01"}]:
        with pytest.raises(ValidationError):
            SPECS.validate_python(raw | bounds)
    for bad in [
        {"type": "string", "required": True, "min": -1},
        {"type": "string", "required": True, "min": 3, "max": 2},
        {"type": "integer", "required": True, "min": 10, "max": 0},
        {"type": "choice_set", "required": True, "min": 2, "max": 1},
        {"type": "matching", "required": True, "min": 2, "max": 1},
        {"type": "matching", "required": True, "distinctMatches": 1},
        {"type": "string", "required": True, "constraints": {"min": 1}},
        {"type": "string", "required": True, "minLength": 1},
        {"type": "boolean", "required": True, "min": 1},
    ]:
        with pytest.raises(ValidationError):
            SPECS.validate_python(bad)


# Answers


FITS: list[tuple[dict[str, Any], Any]] = [
    ({"type": "string", "required": True}, "hello"),
    ({"type": "string", "required": True, "min": 2, "max": 5}, "hello"),
    ({"type": "integer", "required": True, "min": 0, "max": 120}, 24),
    ({"type": "number", "required": False}, 7.5),
    ({"type": "number", "required": False}, 7),
    ({"type": "boolean", "required": True}, False),
    ({"type": "date", "required": True}, "2026-11-18"),
    ({"type": "date", "required": True, "min": "2026-01-01", "max": "2026-12-31"}, "2026-11-18"),
    ({"type": "choice", "required": True}, OPTION),
    ({"type": "choice_set", "required": False}, [OPTION]),
    ({"type": "choice_set", "required": False, "min": 1, "max": 1}, [OPTION]),
    ({"type": "matching", "required": True}, {"pairs": [{"prompt_key": PROMPT, "match_key": OPTION}]}),
    (
        {"type": "matching", "required": True, "min": 2, "max": 2},
        {"pairs": [{"prompt_key": PROMPT, "match_key": OPTION}, {"prompt_key": OPTION, "match_key": OPTION}]},
    ),
]

MISFITS: list[tuple[dict[str, Any], Any]] = [
    ({"type": "integer", "required": True}, True),
    ({"type": "integer", "required": True}, 1.5),
    ({"type": "number", "required": True}, "24"),
    ({"type": "number", "required": True}, False),
    ({"type": "boolean", "required": True}, 1),
    ({"type": "string", "required": True}, None),
    ({"type": "string", "required": True}, 5),
    ({"type": "string", "required": True, "max": 2}, "long"),
    ({"type": "string", "required": True, "min": 5}, "abc"),
    ({"type": "integer", "required": True, "max": 10}, 11),
    ({"type": "integer", "required": True, "min": 10}, 9),
    ({"type": "date", "required": True}, "2026-02-30"),
    ({"type": "date", "required": True}, "18-06-2026"),
    ({"type": "date", "required": True}, 20261118),
    ({"type": "date", "required": True, "max": "2026-01-01"}, "2026-11-18"),
    ({"type": "choice", "required": True}, "readable_option_id"),
    ({"type": "choice", "required": True}, [OPTION]),
    ({"type": "choice", "required": True}, OPTION + 1),
    ({"type": "choice_set", "required": True}, {"selected": [OPTION]}),
    ({"type": "choice_set", "required": True}, OPTION),
    ({"type": "choice_set", "required": True, "min": 1}, []),
    ({"type": "choice_set", "required": True, "max": 1}, [OPTION, OPTION]),
    ({"type": "matching", "required": True}, {"pairs": [{"prompt_id": "a"}]}),
    ({"type": "matching", "required": True}, "pairs"),
    ({"type": "matching", "required": True}, [OPTION]),
    ({"type": "matching", "required": True}, {"pairs": [{"prompt_key": PROMPT, "match_key": OPTION}] * 2}),
    ({"type": "matching", "required": True, "min": 1}, {"pairs": []}),
    ({"type": "matching", "required": True, "max": 0}, {"pairs": [{"prompt_key": PROMPT, "match_key": OPTION}]}),
    (
        {"type": "matching", "required": True, "distinctMatches": True},
        {"pairs": [{"prompt_key": PROMPT, "match_key": OPTION}, {"prompt_key": OPTION, "match_key": OPTION}]},
    ),
]


def test_values_are_checked_against_their_spec():
    for spec, value in FITS:
        check(spec, value)
        raw = answered(value, spec["type"])
        assert json.loads(msgspec.json.encode(ANSWERS.decode(json.dumps(raw)))) == raw
    for spec, value in MISFITS:
        with pytest.raises(ValueError):
            check(spec, value)
            pytest.fail(f"accepted {value!r} for {spec}")
    for value in (1, 1.5):
        answer = ANSWERS.decode(json.dumps(answered(value, "number")))
        assert isinstance(answer, NumberAnswer)
        assert type(answer.answer_value) is type(value) and answer.answer_value == value


def test_answers_have_a_strict_shape():
    for kind in ("string", "integer", "matching"):
        for bad in [{"anything": [1, {"nested": True}]}, [1, 2], None]:
            with pytest.raises(msgspec.DecodeError):
                ANSWERS.decode(json.dumps(answered(bad, kind)))
    for missing in ["answer_value", "field_key", "state", "type"]:
        raw = answered(24, "integer")
        del raw[missing]
        with pytest.raises(msgspec.DecodeError):
            ANSWERS.decode(json.dumps(raw))
    with pytest.raises(msgspec.DecodeError):
        ANSWERS.decode(json.dumps(answered(24, "integer") | {"answer_spec": {"type": "integer", "required": False}}))
    cleared = {"type": "cleared", "field_key": FIELD, "state": "cleared"}
    assert json.loads(msgspec.json.encode(ANSWERS.decode(json.dumps(cleared)))) == cleared
    with pytest.raises(msgspec.DecodeError):
        ANSWERS.decode(json.dumps(cleared | {"answer_value": None}))


# Trusted rules, decoded only from a verified credential: they bound nothing themselves.
TRUSTED = {"definitions.py"}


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
        if path.name in TRUSTED:
            continue
        for cls in ast.parse(path.read_text()).body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for field in cls.body:
                if isinstance(field, ast.AnnAssign):
                    assert not unconstrained(field.annotation), (path, cls.name)


def test_shared_keys_have_identical_pydantic_and_msgspec_boundaries():
    for name, low, high in [("FieldKey", 1, 65535), ("OptionKey", 0, 255), ("PromptKey", 0, 255), ("MatchKey", 0, 255)]:
        alias = getattr(document_types, name)
        adapter = TypeAdapter(alias)
        for value in (low, high):
            assert adapter.validate_python(value) == msgspec.convert(value, alias) == value
        for value in (low - 1, high + 1, True, str(low), float(low)):
            with pytest.raises(ValueError):
                adapter.validate_python(value)
            with pytest.raises(ValueError):
                msgspec.convert(value, alias)
