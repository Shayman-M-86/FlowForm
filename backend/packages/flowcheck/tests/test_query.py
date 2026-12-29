"""``flowcheck query``: every question answers with exact locations, and its
help examples are valid commands."""

import atexit
import json
import re
import shlex
from functools import cache
from typing import Any

import pytest

pytest.importorskip("flowcheck")

from flowcheck import query  # noqa: E402
from support import frozen_repository, system_repository  # noqa: E402


@cache
def index(root):
    found = query.Index(root)
    atexit.register(found.close)
    return found


def answer(root, words) -> tuple[int, dict[str, Any]]:
    args = query.parser().parse_args(["--root", str(root), "--json", *words])
    try:
        data, _ = query.QUESTIONS[args.question]["run"](index(root), args)
        return 0, {"question": args.question, **data}
    except query.QueryError as error:
        return 2, {"question": args.question, "error": str(error)}


def ask(capsys, *words):
    return answer(frozen_repository(), words)


def test_every_help_example_parses():
    for name, spec in query.QUESTIONS.items():
        for example in spec["examples"]:
            arguments = query.parser().parse_args(shlex.split(example))
            assert arguments.question == name


def test_locate_gives_file_lines_and_signature(capsys):
    code, data = ask(capsys, "locate", "app/api/errors.py:104")
    assert code == 0
    [match] = data["matches"]
    assert match["id"] == "app.api.errors.log_exception"
    assert match["file"] == "app/api/errors.py" and match["line"] <= 104 <= match["end_line"]
    assert match["signature"].startswith("def log_exception(")


def test_ambiguous_and_unknown_names_are_errors(capsys):
    code, data = ask(capsys, "callers", "__init__")
    assert code == 2 and re.search(r"matches \d+ entities", data["error"]) and "PermissionGuard.__init__" in data["error"]
    code, data = ask(capsys, "callers", "respons_for")
    assert code == 2 and "response_for" in data["error"]  # suggested


def test_callers_carry_the_call_site(capsys):
    _, data = ask(capsys, "callers", "response_for")
    sites = {(row["entity"]["id"], row["via"]["line"]) for row in data["results"]}
    assert {entity for entity, _ in sites} == {"app.api.errors.application_error", "app.api.errors.log_exception"}
    assert all(row["via"]["file"] == "app/api/errors.py" for row in data["results"])


def test_path_explains_every_step(capsys):
    _, data = ask(capsys, "path", "create_app", "log_exception")
    steps = data["path"]
    assert steps[0]["source"] == "app.core.app.create_app"
    assert steps[-1]["target"] == "app.api.errors.log_exception"
    assert all(step["line"] for step in steps)


def test_graph_returns_nodes_and_located_edges(capsys):
    _, data = ask(capsys, "graph", "log_exception", "--direction", "both")
    ids = {node["id"] for node in data["nodes"]}
    assert {"app.api.errors.log_exception", "app.api.errors.response_for"} <= ids
    assert all(edge["source"] in ids and edge["target"] in ids and edge["line"] for edge in data["edges"])


def test_files_imports_consumers_outline_and_constraints(capsys):
    _, data = ask(capsys, "imports", "app/core/app.py")
    assert any(row["file"] == "app/api/errors.py" and row["cross_domain"] for row in data["imports"])
    assert "litestar" in data["third_party"] and "functools" in data["standard_library"]
    _, data = ask(capsys, "consumers", "app/models/schema/types.py")
    assert {item["module"] for item in data["consumers"]} == {
        "app.features.surveys.routes",
        "app.features.surveys.schemas",
        "app.features.surveys.service",
        "app.models.orm.survey",
    }
    _, data = ask(capsys, "outline", "app/api/errors.py")
    assert [e["id"].rsplit(".", 1)[-1] for e in data["entities"]][:2] == ["response_for", "application_error"]
    _, data = ask(capsys, "constraints", "app/features/surveys/routes.py")
    assert data["role"] == "routes" and any(item["rule"] == "FF-R3-010" for item in data["constraints"])


def test_inputs_metrics_behaviour_and_findings(capsys):
    _, data = ask(capsys, "inputs", "get_grant")
    assert {row["name"] for row in data["inputs"] if row["kind"] == "parameter"} == {"session", "user_id", "project_id", "survey_id"}
    _, data = ask(capsys, "metrics", "get_grant")
    assert "parameters" in data["explanations"]["inputs"]
    assert data["contribution"]["body_size"] > 0 and data["contribution"]["steps"] > 0
    assert "delegation_cost" in data["contribution"]
    assert {"signals", "severe", "actionable", "hotspot"} <= data.keys()
    assert set(data["dimensions"]) == {"visual", "structural", "configurational", "contextual", "lifecycle", "behavioural"}
    _, data = ask(capsys, "behaviour", "failure")
    assert len(data["decisions"]) == 4 and "app.api.errors.RESPONSES" in data["setup"]
    _, data = ask(capsys, "findings", "log_exception", "--rule", "FF-R8")
    assert data["findings"] and all(f["rule"].startswith("FF-R8") for f in data["findings"])


def ask_live(capsys, *words):
    return answer(system_repository(), words)


def test_a_behaviour_named_exactly_is_chosen_over_longer_names_containing_it(capsys):
    _, listing = ask_live(capsys, "behaviour")
    names = [item["name"] for item in listing["behaviours"]]
    name = next(name for name in names if sum(name.lower() in other.lower() for other in names) > 1)
    code, data = ask_live(capsys, "behaviour", name)
    assert code == 0 and data["name"] == name


def test_io_paths_query_exposes_structured_external_sequences(capsys):
    code, data = ask_live(capsys, "io-paths", "app.features.surveys.routes.get_survey")
    assert code == 0 and data["paths"]
    assert {"complete", "notes", "scope"} <= data.keys()
    assert all({"steps", "conditions", "exit", "database", "external"} <= path.keys() for path in data["paths"])


def test_query_cli_formats_success_and_errors(capsys):
    assert query.main(["--root", str(frozen_repository()), "--json", "locate", "log_exception"]) == 0
    assert json.loads(capsys.readouterr().out)["matches"][0]["id"] == "app.api.errors.log_exception"
    assert query.main(["--root", str(frozen_repository()), "--json", "callers", "missing_symbol"]) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_source_returns_one_symbol_with_its_lines(capsys):
    code, data = ask_live(capsys, "source", "app.api.guards.permissions.repository.get_grant")
    assert code == 0
    assert data["source"].lstrip().startswith("async def get_grant(")
    assert data["start"] == data["target"]["line"]
    code, data = ask_live(capsys, "source", "app/api/guards/permissions/repository.py")
    assert code == 2 and "outline" in data["error"]  # a file is not a symbol


def test_tests_find_the_tests_that_exercise_a_symbol(capsys):
    _, data = ask_live(capsys, "tests", "app.api.guards.permissions.repository.get_grant")
    files = {item["file"] for item in data["tests"]}
    assert "tests/test_permission_repository.py" in files
    assert all(item["lines"] for item in data["tests"])


def test_effects_and_schema_narrow_operations_and_system(capsys):
    _, data = ask_live(capsys, "effects", "app/features/projects/service.py")
    kinds = {row["kind"] for row in data["operations"]}
    assert kinds <= {"read", "write", "acquire", "release", "global_state", "hidden_input"} and "write" in kinds
    _, data = ask_live(capsys, "schema", "projects")
    assert data["table"]["store"] == "core" and any(column["name"] == "id" for column in data["table"]["columns"])
    code, data = ask_live(capsys, "schema", "nonexistent")
    assert code == 2 and "tables:" in data["error"]
