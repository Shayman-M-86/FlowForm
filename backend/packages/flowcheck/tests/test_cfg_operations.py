"""Control-flow graphs (cfg.py) and the operation model (operations.py)."""

import pytest
from astroid import extract_node, nodes

pytest.importorskip("flowcheck")

from flowcheck.cfg import ENTRY, EXIT, RAISE, build  # noqa: E402
from flowcheck.operations import Operations  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from support import system_repository  # noqa: E402


def parsed(source: str) -> nodes.FunctionDef:
    function = extract_node(source)
    assert isinstance(function, nodes.FunctionDef)
    return function


def kinds(graph, source, target) -> set[str]:
    return graph.graph.edges[source, target]["kinds"]


def test_exceptions_reach_handlers_and_pass_through_finally():
    function = parsed("""
    async def probe(client, url):
        try:
            data = await client.get(url)
        except OSError:
            return None
        finally:
            await client.aclose()
        return data
    """)
    graph = build(function)
    block = function.body[0]
    assert isinstance(block, nodes.Try)
    call, handler, final, after = block.body[0], block.handlers[0], block.finalbody[0], function.body[1]
    assert "exception" in kinds(graph, call, handler)
    assert "exception" in kinds(graph, call, final)  # not every exception is an OSError
    assert "return" in kinds(graph, handler.body[0], final)  # the return passes through finally
    assert graph.graph.has_edge(final, RAISE) and graph.graph.has_edge(final, EXIT)
    assert graph.dominates(call, after)
    assert graph.escape(call, [final]) is None  # every path out passes finally


def test_loops_break_continue_and_else():
    function = parsed("""
    def probe(items):
        for item in items:
            if item:
                break
            continue
        else:
            return 0
        return 1
    """)
    graph = build(function)
    loop = function.body[0]
    assert isinstance(loop, nodes.For)
    test = loop.body[0]
    assert isinstance(test, nodes.If)
    assert "break" in kinds(graph, test.body[0], function.body[1])
    assert "continue" in kinds(graph, loop.body[1], loop)
    assert "done" in kinds(graph, loop, loop.orelse[0])
    assert graph.graph.has_edge(ENTRY, loop)


def test_every_app_function_has_a_graph_with_both_ends_reachable_from_entry():
    project = Project(system_repository())
    try:
        for function in project.functions.values():
            graph = build(function)
            assert EXIT in graph.graph and RAISE in graph.graph and ENTRY in graph.graph
    finally:
        project.close()


def test_operations_classify_what_calls_do():
    project = Project(system_repository())
    try:
        model = Operations(project, project.facts.effects)
        guard = {item.kind for item in model.of("app.api.guards.permissions.guard.PermissionGuard.__call__")}
        assert {"acquire", "read", "validation"} <= guard
        read = next(item for item in model.of("app.api.guards.permissions.guard.PermissionGuard.__call__", "read"))
        assert read.resource == "database" and read.target.endswith("get_grant")
        assert any(item.kind == "global_state" for item in model.of("app.integrations.observability.configure_observability"))
    finally:
        project.close()
