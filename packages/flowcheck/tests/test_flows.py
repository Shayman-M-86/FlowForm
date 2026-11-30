"""Value provenance: origins, guards and forward slices (flows.py)."""

from pathlib import Path
from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from astroid import nodes  # noqa: E402
from flowcheck.cli import report  # noqa: E402
from flowcheck.engine import Context  # noqa: E402
from flowcheck.flows import Flows  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from test_flowcheck import REPOSITORY  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

MODULE = "app.features.surveys.probes"
PROBES = """
from app.core.errors import ConflictError, NotFoundError

TABLE = {NotFoundError: 404}


def lookup(error):
    return TABLE.get(type(error), 500)


def respond(error):
    status = lookup(error)
    return {"status": status}


def unrelated(value):
    return lookup(value) + 1


def status_of(error):
    if isinstance(error, NotFoundError):
        return 404
    if isinstance(error, ConflictError):
        return 409
    return 500


def guarded(items, flag, value):
    if not flag:
        return
    for item in items:
        if item:
            items.append(value)
    return items


class Box:
    def __init__(self, size):
        self.size = size

    def doubled(self):
        return self.size * 2


def build(n, ignored):
    box = Box(n)
    return box.doubled()
"""


@pytest.fixture
def flows(app_copy):
    (app_copy / "app/features/surveys/probes.py").write_text(dedent(PROBES))
    project = Project(app_copy)
    yield Flows(project)
    project.close()


def names(points):
    return {
        (point.kind, point.symbol.removeprefix(MODULE + "."), point.name)
        for point in points
    }


def call_in(flows, function, text):
    node = flows.project.functions[f"{MODULE}.{function}"]
    return flows.point(
        next(c for c in node.nodes_of_class(nodes.Call) if c.func.as_string() == text)
    )


def test_origins_follow_calls_in_their_calling_context(flows):
    origins = names(flows.origins(flows.returns(f"{MODULE}.respond")))
    assert ("parameter", "respond", "error") in origins
    assert ("global", MODULE, "TABLE") in origins
    assert ("return", "lookup", "") in origins
    # lookup is shared, but respond's result never depends on unrelated's input.
    assert ("parameter", "unrelated", "value") not in origins


def test_affects_returns_only_to_the_caller_it_came_from(flows):
    affected = names(flows.affects(flows.parameter(f"{MODULE}.respond", "error")))
    assert ("return", "respond", "") in affected
    assert ("return", "unrelated", "") not in affected


def test_a_parameter_with_no_context_comes_from_every_caller(flows):
    origins = names(flows.origins(flows.parameter(f"{MODULE}.lookup", "error")))
    assert {("parameter", "respond", "error"), ("parameter", "unrelated", "value")} <= (
        origins
    )


def test_conditions_that_choose_a_return_value_are_origins(flows):
    origins = flows.origins(flows.returns(f"{MODULE}.status_of"))
    guards = {point.name for point in origins if point.kind == "guard"}
    assert guards == {
        "isinstance(error, NotFoundError)",
        "isinstance(error, ConflictError)",
    }
    assert ("symbol", "app.core.errors.ConflictError", "") in names(origins)
    assert ("parameter", "status_of", "error") in names(
        flows.sources(flows.returns(f"{MODULE}.status_of"))
    )


def test_guards_are_innermost_first_and_include_guard_clauses(flows):
    write = call_in(flows, "guarded", "items.append")
    assert [guard.name for guard in flows.guards(write)] == [
        "item",
        "for item in items",
        "not flag",
    ]


def test_mutating_a_local_makes_it_depend_on_the_arguments(flows):
    origins = names(flows.origins(flows.returns(f"{MODULE}.guarded"), control=False))
    assert ("parameter", "guarded", "value") in origins


def test_an_object_carries_what_it_was_built_from(flows):
    origins = names(flows.origins(flows.returns(f"{MODULE}.build")))
    assert ("parameter", "build", "n") in origins
    assert ("field", "Box", "size") in origins
    assert ("parameter", "build", "ignored") not in origins


def test_application_error_status_comes_from_the_category_table(flows):
    errors = "app.api.errors"
    application_error = flows.project.functions[f"{errors}.application_error"]
    response = flows.point(
        next(
            call
            for call in application_error.nodes_of_class(nodes.Call)
            if call.func.as_string() == "ProblemDetailsException"
        )
    )
    origins = flows.origins(response)
    assert ("global", errors, "RESPONSES") in names(origins)
    assert ("field", "app.core.errors.ApplicationError", "detail") in names(origins)
    # Context sensitivity: log_exception also calls response_for, but its
    # exception never reaches application_error's response.
    assert not any(point.symbol == f"{errors}.log_exception" for point in origins)


def test_flow_command_explains_a_line():
    result, code = report(
        REPOSITORY, "flow", "HEAD", [], location="app/api/errors.py:110"
    )
    assert code == 0
    [condition] = [item for item in result["points"] if item["kind"] == "guard"]
    assert "app.api.errors.RESPONSES (app/api/errors.py:55)" in condition["origins"]
    assert any("logger.warning" in text for text in condition["affects"])
    with pytest.raises(ValueError, match="FILE:LINE"):
        report(REPOSITORY, "flow", "HEAD", [], location="app/api/errors.py")


def test_ctx_graph_exposes_flows():
    project = Project(Path(REPOSITORY))
    try:
        assert Context(project).graph.flows.graph.number_of_nodes() > 0
    finally:
        project.close()
