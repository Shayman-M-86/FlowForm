"""The request-failure pipeline (failures.py) and behaviour complexity (behaviour.py)."""

import pytest
from astroid import extract_node

pytest.importorskip("flowcheck")

from flowcheck.cli import report  # noqa: E402
from flowcheck.failures import Pipeline  # noqa: E402
from flowcheck.flows import Flows  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.structure import profile  # noqa: E402
from test_flowcheck import REPOSITORY  # noqa: E402

ERRORS = "app.api.errors"


@pytest.fixture(scope="module")
def pipeline():
    project = Project(REPOSITORY)
    yield Pipeline(project, Flows(project))
    project.close()


def test_registrations_are_traced_through_builders(pipeline):
    found = {(p.function, p.mechanism) for p in pipeline.participants}
    assert found == {
        (f"{ERRORS}.application_error", "problem map"),
        (f"{ERRORS}.unexpected_error", "handler"),
        (f"{ERRORS}.log_exception", "logging hook"),
    }


def test_each_participant_knows_where_the_exception_is(pipeline):
    exception = {
        p.function: [e.kind for e in p.exception] for p in pipeline.participants
    }
    assert exception[f"{ERRORS}.application_error"] == ["parameter"]
    assert exception[f"{ERRORS}.log_exception"] == ["call"]  # sys.exception()


def test_dispatched_types_include_registered_keys(pipeline):
    assert {
        "app.core.errors.ApplicationError",
        "litestar.exceptions.HTTPException",
    } <= pipeline.dispatched


def test_complexity_scores_behaviours_and_functions():
    result, code = report(REPOSITORY, "complexity", "HEAD", [])
    assert code == 0
    behaviours = {row["behaviour"]: row for row in result["behaviours"]}
    failure = behaviours["failure: a raised exception"]
    assert failure["mechanisms"] == 3
    assert f"{ERRORS}.response_for" in failure["runs"]
    assert failure["findings"] >= 1
    startup = behaviours["startup: app.core.app.create_app"]
    assert startup["functions"] > failure["functions"]
    scores = [row["score"] for row in result["behaviours"]]
    assert scores == sorted(scores, reverse=True)
    reach = {row["function"]: row for row in result["functions"]}
    assert reach["app.core.app.create_app"]["functions"] == startup["functions"]


def test_structural_profile_of_the_database_probe():
    project = Project(REPOSITORY)
    try:
        shape = profile(
            project.functions["app.features.health.service.check_databases"]
        )
    finally:
        project.close()
    assert shape.densest == ("loop", "try", "context", "async context")
    assert (shape.depth, shape.path_kinds, shape.contexts) == (4, 4, 3)
    assert shape.exceptions == 3  # try, handler, raise ... from
    assert shape.suspensions == 2  # async with, await


def test_elif_chains_and_nested_ifs_are_one_mechanism():
    function = extract_node("""
    def decide(a, b):
        if a:
            if b:
                return 1
        elif b:
            return 2
        else:
            return 3
    """)
    shape = profile(function)
    assert (shape.depth, shape.kinds, shape.path_kinds, shape.transitions) == (
        2,
        1,
        1,
        0,
    )
