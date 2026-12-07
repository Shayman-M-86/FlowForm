"""Caller scores follow entry points; implementation size stays inspectable."""

from types import SimpleNamespace

import networkx as nx
import pytest
from flowcheck import behaviour, hotspots
from flowcheck.counting import FunctionCounter
from flowcheck.project import Project
from support import build_routes


def measured(counter, root):
    result = counter.function(root)
    return result["function_score"], {g["entry_point"]: set(g["functions"]) for g in result["function_groups"]}


@pytest.mark.parametrize("helpers", [1, 10, 50])
def test_more_exclusive_helpers_do_not_increase_the_callers_score(helpers):
    private = {f"helper_{i}" for i in range(helpers)}
    graph = nx.DiGraph([("endpoint", "operation"), *(("operation", name) for name in private)])
    counter = FunctionCounter(graph)
    assert measured(counter, "endpoint") == (2, {"endpoint": {"endpoint"}, "operation": {"operation", *private}})
    # The implementation is expanded when inspected in its own right.
    assert counter.function("operation")["function_score"] == 1
    assert counter.function("operation")["fan_out"] == 0
    assert measured(counter, "operation")[1] == {"operation": {"operation", *private}}


def test_multiple_consumers_can_share_one_entry_point():
    graph = nx.DiGraph([("a", "operation"), ("b", "operation"), ("operation", "step"), ("operation", "leaf")])
    counter = FunctionCounter(graph)
    assert counter.function("a")["function_score"] == counter.function("b")["function_score"] == 2
    assert measured(counter, "a")[1]["operation"] == {"operation", "step", "leaf"}


@pytest.mark.parametrize("bypass", ["call", "reference", "framework"])
def test_bypassing_the_entry_point_exposes_the_shared_helper(bypass):
    graph = nx.DiGraph([("endpoint", "operation"), ("operation", "step"), ("step", "leaf")])
    references = []
    roots = []
    if bypass == "call":
        graph.add_edge("other", "step")
    elif bypass == "reference":
        references = [("registration_module", "step")]
    else:
        roots = ["step"]
    count, groups = measured(FunctionCounter(graph, roots=roots, references=references), "endpoint")
    assert count == 3
    assert groups == {"endpoint": {"endpoint"}, "operation": {"operation"}, "step": {"step", "leaf"}}


def test_shared_helpers_inside_a_boundary_remain_encapsulated():
    graph = nx.DiGraph([("endpoint", "operation"), ("operation", "a"), ("operation", "b"), ("a", "shared"), ("b", "shared")])
    assert measured(FunctionCounter(graph), "endpoint")[1]["operation"] == {"operation", "a", "b", "shared"}


def test_cycles_and_disconnected_callers_have_no_arbitrary_hidden_entry():
    graph = nx.DiGraph([("a", "b"), ("b", "a"), ("endpoint", "operation"), ("operation", "step"), ("b", "step")])
    counter = FunctionCounter(graph)
    assert counter.function("a")["function_score"] == 3
    assert counter.function("endpoint")["function_score"] == 3


def test_multiple_behaviour_roots_are_expanded_without_counting_twice():
    graph = nx.DiGraph([("handler", "operation"), ("guard", "operation"), ("operation", "helper")])
    counter = FunctionCounter(graph)
    assert counter.measure(set(graph), ["guard", "handler"])["function_score"] == 3


def test_flat_fan_out_scores_better_than_a_chain_with_the_same_functions():
    flat = nx.DiGraph([("endpoint", "operation"), *(("operation", f"step_{i}") for i in range(10))])
    chain = nx.DiGraph(
        zip(["endpoint", "operation", *[f"step_{i}" for i in range(10)]], ["operation", *[f"step_{i}" for i in range(10)]], strict=False)
    )
    fan_out = FunctionCounter(flat).function("endpoint")
    nested = FunctionCounter(chain).function("endpoint")
    assert fan_out["function_score"] == 2 and fan_out["nesting_penalty"] == 0
    assert nested["function_score"] == 11 and nested["nesting_penalty"] == 9


@pytest.mark.parametrize("layers", [1, 2, 5])
def test_forwarding_wrappers_never_lower_the_score(layers):
    graph = nx.DiGraph([("endpoint", "operation"), *(("operation", f"step_{i}") for i in range(10))])
    original = FunctionCounter(graph)
    wrappers = [f"wrapper_{i}" for i in range(layers)]
    graph.remove_edge("endpoint", "operation")
    graph.add_edges_from(zip(["endpoint", *wrappers], [*wrappers, "operation"], strict=True))
    wrapped = FunctionCounter(graph, roots=["endpoint"], forwarders=wrappers)
    assert wrapped.function("endpoint")["function_score"] == original.function("endpoint")["function_score"] + layers
    assert wrapped.function(wrappers[0])["function_score"] == original.function("operation")["function_score"] + layers


def test_a_recursive_implementation_does_not_get_zero_depth():
    graph = nx.DiGraph([("endpoint", "operation"), ("operation", "a"), ("a", "b"), ("b", "operation")])
    result = FunctionCounter(graph).function("endpoint")
    assert result["function_score"] == 3 and result["nesting_penalty"] == 1


def test_passing_an_operation_through_callbacks_does_not_make_it_cheaper(tmp_path):
    root = build_routes(tmp_path)
    source = root / "app/features/surveys/service.py"
    implementation = (
        "def operation(x, y):\n    return a(x) + b(y) + c(x)\n"
        "def a(x):\n    return x\n"
        "def b(y):\n    return y\n"
        "def c(x):\n    return x\n"
        "def delegate(callback, *args):\n    return callback(*args)\n"
        "def delegate_again(callback, *args):\n    return delegate(callback, *args)\n"
    )
    scores = []
    for call in ["operation(project_id, survey_id)", "delegate_again(operation, project_id, survey_id)"]:
        source.write_text(implementation + f"async def get_survey(project_id, survey_id):\n    return {call}\n")
        project = Project(root)
        try:
            rows = behaviour.measure(project, [])
            route = next(row for row in rows["behaviours"] if row["behaviour"].startswith("GET "))
            assert "app.features.surveys.service.operation" in route["runs"]
            assert "app.features.surveys.service.a" in route["runs"]
            scores.append(route["function_score"])
        finally:
            project.close()
    assert scores[1] >= scores[0]


def test_endpoint_limits_use_the_score_and_keep_findings_and_raw_counts(tmp_path):
    root = build_routes(tmp_path)
    source = root / "app/features/surveys/service.py"
    source.write_text(
        "async def get_survey(project_id, survey_id):\n    return "
        + " + ".join(f"step_{i}()" for i in range(12))
        + "\n"
        + "\n".join(f"def step_{i}():\n    return {i}\n" for i in range(12))
    )
    (root / "pyproject.toml").write_text("[tool.flowcheck.hotspots.behaviours]\nfunction_score = 3\n")
    with_project = Project(root)
    try:
        finding = SimpleNamespace(path="app/features/surveys/service.py", symbol="step_0")
        complexity = behaviour.measure(with_project, [finding])
        endpoint = next(row for row in complexity["behaviours"] if row["behaviour"].startswith("GET "))
        assert endpoint["functions"] == 14 and endpoint["function_score"] == 2
        assert endpoint["findings"] == 1
        assert len(endpoint["runs"]) == 14
        service = next(row for row in complexity["functions"] if row["function"] == "app.features.surveys.service.get_survey")
        assert service["function_score"] == 1
        rows = hotspots.report(with_project, [])
        route = next(row for row in rows["behaviours"] if row["name"].startswith("GET "))
        assert route["metrics"]["functions"] == 14
        assert route["metrics"]["function_score"] == 2
        assert "function_score" not in route["over"]
        # Interface count still reflects encapsulation; the separate reading
        # cost prevents a flat fan-out of tiny helpers from being free overall.
        assert route["metrics"]["delegation"] == 12 and route["actionable"]
        own = next(row for row in rows["functions"] if row["name"] == "app.features.surveys.routes.get_survey")
        assert own["raw_reach"] == 13 and own["metrics"]["reach"] == 1
        implementation = next(row for row in rows["functions"] if row["name"] == "app.features.surveys.service.get_survey")
        assert implementation["raw_fan_out"] == 12
        assert implementation["metrics"]["fan_out"] == implementation["metrics"]["reach"] == 0
        assert not {"fan_out", "reach"} & set(implementation["over"])
        # Another endpoint consumer reaches through the interface to a helper.
        (root / "app/consumer.py").write_text("from app.features.surveys.service import step_0\ndef bypass():\n    return step_0()\n")
    finally:
        with_project.close()
    project = Project(root)
    try:
        rows = hotspots.report(project, [])
        route = next(row for row in rows["behaviours"] if row["name"].startswith("GET "))
        assert route["metrics"]["function_score"] == 3
        assert "function_score" in route["over"]
    finally:
        project.close()
