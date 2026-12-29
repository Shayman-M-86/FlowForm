"""Complexity dimensions (dimensions.py), validated on a before/after pair:
the same OpenTelemetry setup, represented two ways (fixtures/observability).

The refactor keeps every provider, exporter and instrumentor, so the
configurational measurements must stay put, while the representational ones
(captured context, escaping closures, embedded policy, exposed cleanup, mixed
roles, expression depth) must fall. The extra top-level functions must cost
nothing: no dimension counts functions."""

from pathlib import Path

import pytest
from astroid import nodes, parse

pytest.importorskip("flowcheck")

from flowcheck.dimensions import DIMENSIONS, profile  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "observability"


def functions(name: str) -> dict:
    tree = parse((FIXTURES / f"{name}.py").read_text(), module_name=f"fixture_{name}")
    return {node.name: node for node in tree.nodes_of_class((nodes.FunctionDef, nodes.AsyncFunctionDef))}


def measured(name: str) -> dict:
    return {key: profile(key, node).values for key, node in functions(name).items()}


@pytest.fixture(scope="module")
def before():
    return measured("before")


@pytest.fixture(scope="module")
def after():
    return measured("after")


def test_the_closure_is_measured_where_it_lives(before):
    outer, closure = before["configure_observability"], before["telemetry"]
    assert (outer["captured"], outer["escaping"], outer["roles"]) == (4, 1, 3)
    assert outer["inline"] == 1  # the lambda in OpenTelemetryConfig
    assert closure["exposed"] == 5  # six releases in one finally


def test_inherent_configuration_is_unchanged(before, after):
    for name in ("constructions", "global_writes"):
        assert after["configure_observability"][name] == before["configure_observability"][name]


def test_representation_gets_simpler(before, after):
    old, new = before["configure_observability"], after["configure_observability"]
    assert (new["captured"], new["escaping"], new["inline"]) == (0, 0, 0)
    assert new["roles"] < old["roles"]
    assert new["depth"] < old["depth"]
    assert new["annotation"] < old["annotation"]
    assert after["telemetry_lifespan"]["exposed"] == 0
    assert all(values["captured"] == 0 for values in after.values())


def test_more_functions_cost_nothing(before, after):
    assert len(after) > len(before)
    representational = ("captured", "escaping", "inline", "exposed", "roles", "deferred")
    assert sum(v[m] for v in after.values() for m in representational) < sum(v[m] for v in before.values() for m in representational)
    assert not any("functions" in names for names in DIMENSIONS.values())
