"""``flowcheck query``: every question answers with exact locations, and its
help examples are valid commands."""

import json
import re
import shlex

import pytest

pytest.importorskip("flowcheck")

from flowcheck import query  # noqa: E402
from support import frozen_repository  # noqa: E402


def ask(capsys, *words):
    code = query.main(["--root", str(frozen_repository()), "--json", *words])
    out = capsys.readouterr().out
    return code, json.loads(out)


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
    _, data = ask(capsys, "imports", "app/core/container.py")
    assert any(row["file"] == "app/api/errors.py" and row["cross_domain"] for row in data["imports"])
    assert "litestar" in data["third_party"] and "functools" in data["standard_library"]
    _, data = ask(capsys, "consumers", "app/models/schema/types.py")
    assert len(data["consumers"]) >= 10
    _, data = ask(capsys, "outline", "app/api/errors.py")
    assert [e["id"].rsplit(".", 1)[-1] for e in data["entities"]][:2] == ["response_for", "application_error"]
    _, data = ask(capsys, "constraints", "app/features/surveys/routes.py")
    assert data["role"] == "routes" and any(item["rule"] == "FF-R3-010" for item in data["constraints"])


def test_inputs_metrics_behaviour_and_findings(capsys):
    _, data = ask(capsys, "inputs", "get_grant")
    assert {row["name"] for row in data["inputs"] if row["kind"] == "parameter"} == {"session", "user_id", "project_id", "survey_id"}
    _, data = ask(capsys, "metrics", "get_grant")
    assert "parameters" in data["explanations"]["inputs"]
    assert set(data["dimensions"]) == {"visual", "structural", "configurational", "contextual", "lifecycle", "behavioural"}
    _, data = ask(capsys, "behaviour", "failure")
    assert len(data["decisions"]) == 4 and "app.api.errors.RESPONSES" in data["setup"]
    _, data = ask(capsys, "findings", "log_exception", "--rule", "FF-R8")
    assert data["findings"] and all(f["rule"].startswith("FF-R8") for f in data["findings"])
