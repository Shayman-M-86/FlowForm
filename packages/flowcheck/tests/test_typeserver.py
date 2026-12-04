"""The type server answers for each project's own snapshot, or fails loudly."""

from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from astroid import nodes  # noqa: E402
from flowcheck import typeserver  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from support import SERVICE, append  # noqa: E402
from support import app_copy as app_copy  # noqa: E402

SESSION = "sqlalchemy.ext.asyncio.session.AsyncSession"
pytestmark = pytest.mark.inferred_types
PROBE = """
from sqlalchemy.ext.asyncio import AsyncSession
import httpx
async def probe(session: AsyncSession, client: httpx.AsyncClient, rows: list[int]):
    alias = session
    await alias.execute("SELECT 1")
    for item in (session,):
        pass
    maybe = session if rows else None
    unknown = undefined_helper()
    return alias, item, maybe, client, rows, unknown
"""


def returned(project) -> dict[str, nodes.NodeNG]:
    function = project.functions["app.features.surveys.service.probe"]
    [statement] = [n for n in function.body if isinstance(n, nodes.Return)]
    assert isinstance(statement.value, nodes.Tuple)
    names = PROBE.split("return ")[1].strip().split(", ")
    return {name: node for name, node in zip(names, statement.value.elts, strict=True) if isinstance(node, nodes.NodeNG)}


def test_inferred_types_resolve_to_vocabulary_names(app_copy):
    append(app_copy, SERVICE, dedent(PROBE))
    project = Project(app_copy)
    try:
        names = returned(project)
        function = project.functions["app.features.surveys.service.probe"]
        call = next(node for node in function.nodes_of_class(nodes.Call) if node.func.as_string() == "alias.execute")
        assert project.operation(call) == "database"
        assert project.types.symbols(names["alias"]) == {SESSION}
        assert project.types.symbols(names["item"]) == {SESSION}
        # Optional members drop None; the union stays visible on the type.
        assert project.types.symbols(names["maybe"]) == {SESSION}
        maybe = project.types.of(names["maybe"])
        assert maybe is not None and maybe.kind == "union"
        assert project.types.symbols(names["client"]) == {"httpx._client.AsyncClient"}
        rows = project.types.of(names["rows"])
        assert rows is not None and rows.name == "builtins.list"
        assert rows.args[0].name == "builtins.int"
        assert project.types.symbols(names["unknown"]) == frozenset()
    finally:
        project.close()


def test_close_stops_the_server_and_a_later_query_restarts_it(app_copy):
    append(app_copy, SERVICE, dedent(PROBE))
    project = Project(app_copy)
    names = returned(project)
    project.types.of(names["alias"])
    process = project.types._process
    assert process is not None
    project.close()
    assert process.wait(timeout=5) == 0
    assert project.types.symbols(names["item"]) == {SESSION}
    project.close()


def test_unsupported_protocol_is_an_analysis_error(app_copy, monkeypatch):
    append(app_copy, SERVICE, dedent(PROBE))
    monkeypatch.setattr(typeserver, "SUPPORTED_PROTOCOL", "9.")
    project = Project(app_copy)
    try:
        with pytest.raises(ValueError, match="TSP"):
            project.types.of(returned(project)["alias"])
    finally:
        project.close()
